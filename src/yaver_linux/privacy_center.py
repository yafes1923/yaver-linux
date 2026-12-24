"""Privacy & Security Center — transparent, real-data-flow privacy inventory and permission controls.

Design & Honesty Invariants:
- NEVER makes fake privacy guarantees (e.g., never claims "nothing goes to the cloud" when an
  external AI provider, web search provider, or cloud voice engine is active).
- NEVER reads, logs, or returns KWallet secret values, API keys, OAuth tokens, or KDE Portal
  restore token contents. Portal files are inspected for existence/scope only.
- NEVER mutates or deletes real user memory, conversations, or external files during `summary()`.
- `revoke_permission("memory_learning")` pauses new recording only and preserves existing personal
  memory notes and conversations intact.
- `revoke_permission("knowledge_index")` clears only the local FTS5 index; disk documents remain
  untouched.
- Every returned string is masked for user home directories (`~`) and accidental secret patterns
  (0 secrets, 0 tokens, 0 raw `/home/<user>` paths).
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import shutil
import sqlite3
import stat
from urllib.parse import urlparse
from typing import Any

from .db_recovery import connect, connect_readonly
from .knowledge_hub import KnowledgeHub
from .preferences import Preferences
from .rollback_manager import RollbackManager, _dir_size_bytes, _format_bytes, mask_home_path
from .sensitive_text import mask_personal, mask_secrets
from .storage import EventStore

_PORTAL_TOKEN_FILES: tuple[tuple[str, str], ...] = (
    ("screencast.json", "Ekran paylaşımı (ScreenCast)"),
    ("screen-share.json", "Ekran paylaşımı (ScreenShare)"),
    ("remote-desktop.json", "Uzaktan denetim (RemoteDesktop)"),
    ("input-only.json", "Klavye/fare girdi kontrolü (InputOnly)"),
)

_PROVIDER_LABELS_TR: dict[str, str] = {
    "codex": "ChatGPT / Codex",
    "antigravity_acp": "Antigravity ACP (Gemini)",
    "openai_api": "OpenAI API (Ücretli)",
    "openrouter_free": "OpenRouter (:free · Ücretsiz Katman)",
}


def _client_installed(program: str) -> bool:
    return bool(shutil.which(program)) or (Path.home() / ".local" / "bin" / program).exists()


def _file_with_wal_size(path: Path) -> int:
    total = 0
    for candidate in (path, Path(f"{path}-wal"), Path(f"{path}-shm")):
        try:
            st = candidate.lstat()
            if stat.S_ISREG(st.st_mode):
                total += int(st.st_size)
        except OSError:
            continue
    return total


def _open_ro_sqlite(path: Path) -> sqlite3.Connection | None:
    if not path.is_file() or path.is_symlink():
        return None
    try:
        conn = connect_readonly(path, timeout=0.5)
        conn.row_factory = sqlite3.Row
        return conn
    except sqlite3.Error:
        return None


def _sanitize_value(value: Any, *, real_home: Path | None = None) -> Any:
    if isinstance(value, str):
        masked = mask_home_path(value, real_home=real_home)
        return mask_personal(mask_secrets(masked))
    if isinstance(value, dict):
        return {str(k): _sanitize_value(v, real_home=real_home) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_value(item, real_home=real_home) for item in value]
    return value


def _endpoint_host_label(endpoint: str) -> str:
    raw = str(endpoint or "").strip()
    if not raw:
        return "yerel/varsayılan"
    try:
        parsed = urlparse(raw)
        host = parsed.hostname or ""
        if host in ("127.0.0.1", "localhost", "::1"):
            return f"yerel ({host})"
        return host or "yapılandırılmış uç nokta"
    except ValueError:
        return "yapılandırılmış uç nokta"


class PrivacyCenterService:
    """Real-data-flow Privacy Center inspecting local state without ever touching secrets."""

    def __init__(
        self,
        runtime_dir: Path | str,
        preferences: Preferences | None = None,
        memory_dir: Path | str | None = None,
        *,
        portal_dir: Path | str | None = None,
        knowledge_hub_path: Path | str | None = None,
        learning_db_path: Path | str | None = None,
        research_cache_path: Path | str | None = None,
        real_home: Path | None = None,
    ) -> None:
        self.runtime_dir = Path(runtime_dir).expanduser().resolve()
        self.runtime_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._real_home = real_home
        self._profile_root = (
            self.runtime_dir.parent if self.runtime_dir.name == "runtime" else self.runtime_dir
        )

        self.preferences = preferences if preferences is not None else Preferences(self.runtime_dir)
        self.memory_dir = (
            Path(memory_dir).expanduser().resolve()
            if memory_dir is not None
            else (self.runtime_dir / "personal")
        )
        self.portal_dir = (
            Path(portal_dir).expanduser().resolve()
            if portal_dir is not None
            else (self.runtime_dir / "screen-portal")
        )
        self._knowledge_hub_path_override = (
            Path(knowledge_hub_path).expanduser().resolve() if knowledge_hub_path is not None else None
        )
        self._learning_db_path_override = (
            Path(learning_db_path).expanduser().resolve() if learning_db_path is not None else None
        )
        self._research_cache_path_override = (
            Path(research_cache_path).expanduser().resolve() if research_cache_path is not None else None
        )
        self._pause_marker_path = self.runtime_dir / "privacy-state.json"

    # ---- Path resolution (strictly inside runtime_dir / profile_root / explicit overrides) ----

    def _memory_db_path(self) -> Path:
        return self.memory_dir / "memory.sqlite3"

    def _learning_db_path(self) -> Path:
        if self._learning_db_path_override is not None:
            return self._learning_db_path_override
        candidates = [self.runtime_dir / "learning" / "learning.sqlite3"]
        if self._profile_root != self.runtime_dir:
            candidates.append(self._profile_root / "learning" / "learning.sqlite3")
        for cand in candidates:
            if cand.is_file() and not cand.is_symlink():
                return cand
        return candidates[0]

    def _knowledge_db_path(self) -> Path:
        if self._knowledge_hub_path_override is not None:
            p = self._knowledge_hub_path_override
            return p if p.suffix.lower() in (".sqlite3", ".db", ".sqlite") else (p / "knowledge_hub.sqlite3")
        candidates = [
            self.runtime_dir / "knowledge_hub.sqlite3",
            self.runtime_dir / "knowledge" / "knowledge_hub.sqlite3",
            self.memory_dir / "knowledge_hub.sqlite3",
        ]
        for cand in candidates:
            if cand.is_file() and not cand.is_symlink():
                return cand
        return candidates[0]

    def _research_cache_path(self) -> Path:
        if self._research_cache_path_override is not None:
            return self._research_cache_path_override
        candidates = [self.runtime_dir / "research-cache.sqlite3"]
        if self._profile_root != self.runtime_dir:
            candidates.append(self._profile_root / "research-cache.sqlite3")
        for cand in candidates:
            if cand.is_file() and not cand.is_symlink():
                return cand
        return candidates[0]

    def _events_db_path(self) -> Path:
        return self.runtime_dir / "events.sqlite3"

    def _quarantine_dir(self) -> Path:
        return self.runtime_dir / "quarantine"

    def _rollbacks_dir(self) -> Path:
        return self.runtime_dir / "rollbacks"

    def _read_privacy_state(self) -> dict[str, Any]:
        if not self._pause_marker_path.is_file() or self._pause_marker_path.is_symlink():
            return {}
        try:
            fd = os.open(self._pause_marker_path, os.O_RDONLY | os.O_NOFOLLOW)
            with os.fdopen(fd, "rb") as fh:
                data = json.loads(fh.read(32768).decode("utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _write_privacy_state(self, state: dict[str, Any]) -> None:
        if self._pause_marker_path.is_symlink():
            raise ValueError("Gizlilik durum dosyası sembolik bağlantı olamaz.")
        self.runtime_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.runtime_dir / ".privacy-state.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(json.dumps(state, ensure_ascii=False, indent=2).encode("utf-8"))
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, self._pause_marker_path)
        except Exception:
            tmp.unlink(missing_ok=True)
            raise

    # ---- Read-only state readers ----

    def _inspect_portal_tokens(self) -> dict[str, Any]:
        """Inspect presence and scope of KDE Portal restore files WITHOUT reading/exposing tokens."""
        scopes: list[str] = []
        files_present: list[str] = []
        if self.portal_dir.is_dir() and not self.portal_dir.is_symlink():
            for fname, scope_tr in _PORTAL_TOKEN_FILES:
                fpath = self.portal_dir / fname
                try:
                    st = fpath.lstat()
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode) and st.st_size > 2:
                    files_present.append(fname)
                    scopes.append(scope_tr)
        return {
            "token_count": len(files_present),
            "scopes": scopes,
            "files_present": files_present,
            "has_tokens": bool(files_present),
        }

    def _inspect_memory_db(self) -> dict[str, Any]:
        db_path = self._memory_db_path()
        info = {
            "exists": db_path.is_file() and not db_path.is_symlink(),
            "size_bytes": _file_with_wal_size(db_path),
            "memory_enabled": True,
            "history_enabled": True,
            "voice_text_enabled": False,
            "memory_count": 0,
            "conversation_count": 0,
            "message_count": 0,
        }
        marker = self._read_privacy_state()
        if marker.get("memory_learning_paused"):
            info["memory_enabled"] = False
        conn = _open_ro_sqlite(db_path)
        if conn is None:
            return info
        try:
            row = conn.execute("SELECT enabled, history, voice FROM settings WHERE id = 1").fetchone()
            if row is not None:
                info["memory_enabled"] = bool(row["enabled"])
                info["history_enabled"] = bool(row["history"])
                info["voice_text_enabled"] = bool(row["voice"])
        except sqlite3.Error:
            pass
        for table, key in (
            ("memories", "memory_count"),
            ("conversations", "conversation_count"),
            ("messages", "message_count"),
        ):
            try:
                cnt = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
                if cnt is not None:
                    info[key] = int(cnt[0] or 0)
            except sqlite3.Error:
                pass
        conn.close()
        return info

    def _inspect_learning_db(self) -> dict[str, Any]:
        db_path = self._learning_db_path()
        learning_dir = db_path.parent
        info = {
            "exists": db_path.is_file() and not db_path.is_symlink(),
            "size_bytes": _dir_size_bytes(learning_dir) if learning_dir.is_dir() else _file_with_wal_size(db_path),
            "enabled": True,
            "lesson_count": 0,
            "episode_count": 0,
        }
        marker = self._read_privacy_state()
        if marker.get("memory_learning_paused"):
            info["enabled"] = False
        conn = _open_ro_sqlite(db_path)
        if conn is None:
            return info
        try:
            row = conn.execute("SELECT settings_json FROM learning_settings WHERE id = 1").fetchone()
            if row is not None:
                parsed = json.loads(str(row["settings_json"] or "{}"))
                if isinstance(parsed, dict) and "enabled" in parsed:
                    info["enabled"] = bool(parsed["enabled"])
        except (sqlite3.Error, ValueError):
            pass
        for table, key in (("learned_lessons", "lesson_count"), ("learning_episodes", "episode_count")):
            try:
                cnt = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
                if cnt is not None:
                    info[key] = int(cnt[0] or 0)
            except sqlite3.Error:
                pass
        conn.close()
        return info

    def _inspect_knowledge_hub(self) -> dict[str, Any]:
        db_path = self._knowledge_db_path()
        info = {
            "exists": db_path.is_file() and not db_path.is_symlink(),
            "size_bytes": _file_with_wal_size(db_path),
            "root_count": 0,
            "document_count": 0,
        }
        conn = _open_ro_sqlite(db_path)
        if conn is None:
            return info
        for table, key in (("indexed_roots", "root_count"), ("indexed_documents", "document_count")):
            try:
                cnt = conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()
                if cnt is not None:
                    info[key] = int(cnt[0] or 0)
            except sqlite3.Error:
                pass
        conn.close()
        return info

    def _inspect_events_db(self) -> dict[str, Any]:
        db_path = self._events_db_path()
        info = {
            "exists": db_path.is_file() and not db_path.is_symlink(),
            "size_bytes": _file_with_wal_size(db_path),
            "event_count": 0,
        }
        conn = _open_ro_sqlite(db_path)
        if conn is None:
            return info
        try:
            cnt = conn.execute("SELECT COUNT(*) FROM events").fetchone()
            if cnt is not None:
                info["event_count"] = int(cnt[0] or 0)
        except sqlite3.Error:
            pass
        conn.close()
        return info

    # ---- 7 Privacy Center Sections ----

    def _build_connected_providers(self) -> list[dict[str, Any]]:
        v = self.preferences.values
        active_chat = str(v.get("chatProvider") or "codex")
        manual_disc = v.get("manualDisconnect") if isinstance(v.get("manualDisconnect"), dict) else {}
        acct_profiles = v.get("accountProfiles") if isinstance(v.get("accountProfiles"), dict) else {}
        api_service = str(v.get("openaiApiService") or "openai")

        # A preference is not a connection: without its program on this computer a provider cannot receive anything.
        codex_here, acp_here = _client_installed("codex"), _client_installed("agy")
        codex_connected = codex_here and (
            bool(acct_profiles.get("codex")) or (active_chat == "codex" and not manual_disc.get("codex"))
        )
        acp_connected = acp_here and (
            (bool(acct_profiles.get("antigravity_acp")) or bool(v.get("acpAutoConnect", True)))
            and not bool(manual_disc.get("antigravity_acp"))
        )
        openai_connected = bool(v.get("openaiApiConfigured")) and api_service == "openai" and not bool(
            manual_disc.get("openai_api")
        )
        openrouter_free_connected = (
            bool(v.get("openrouterFreeConfigured"))
            or (bool(v.get("openaiApiConfigured")) and api_service == "openrouter_free")
        )

        # Web search providers (only non-secret boolean flags + endpoint host)
        configured_search: list[str] = []
        for pref_key, label in (
            ("braveConfigured", "Brave"),
            ("serperConfigured", "Serper"),
            ("exaConfigured", "Exa"),
            ("tavilyConfigured", "Tavily"),
        ):
            if v.get(pref_key):
                configured_search.append(label)
        endpoint_label = _endpoint_host_label(str(v.get("searchEndpoint") or ""))
        search_disabled = set(v.get("searchDisabledProviders") or [])
        search_active = bool(configured_search) or ("searxng" not in search_disabled)

        # Voice/Media local vs cloud
        tts_engine = str(v.get("ttsEngine") or "pocket")
        stt_engine = str(v.get("sttEngine") or "local")
        cloud_voice_active = (tts_engine == "chirp3" and bool(v.get("chirp3ApiConfigured"))) or (
            stt_engine != "local" and bool(v.get("sttApiConfigured"))
        )

        providers = [
            {
                "id": "codex",
                "name": "ChatGPT / Codex",
                "category": "ai_provider",
                "connected": codex_connected,
                "active": active_chat == "codex" and codex_connected,
                "cloud_data_leaves_device": True,
                "status_tr": "Etkin sağlayıcı" if (active_chat == "codex" and codex_connected) else ("Bağlı" if codex_connected else ("Bağlı değil" if codex_here else "Programı kurulu değil")),
                "policy_summary_tr": (
                    "Aktif kullanıldığında sohbet mesajları ve seçili tur bağlamı OpenAI Codex "
                    "hizmetine gönderilir; açıkça eklendiğinde dosya/ekran özeti paylaşılır."
                ),
            },
            {
                "id": "antigravity_acp",
                "name": "Antigravity ACP (Gemini)",
                "category": "ai_provider",
                "connected": acp_connected,
                "active": active_chat == "antigravity_acp" and acp_connected,
                "cloud_data_leaves_device": True,
                "status_tr": "Etkin sağlayıcı" if (active_chat == "antigravity_acp" and acp_connected) else ("Hazır / Bağlı" if acp_connected else ("Bağlı değil" if acp_here else "Programı kurulu değil")),
                "policy_summary_tr": (
                    "Aktif kullanıldığında sohbet mesajları ve seçili tur bağlamı Antigravity ACP "
                    "(Google Gemini) hattına iletilir; KWallet sırları ve ham çerezler gönderilmez."
                ),
            },
            {
                "id": "openai_api",
                "name": "OpenAI API (Ücretli)",
                "category": "ai_provider",
                "connected": openai_connected,
                "active": active_chat == "openai_api" and openai_connected,
                "cloud_data_leaves_device": True,
                "status_tr": "Etkin (bütçe korumalı)" if (active_chat == "openai_api" and openai_connected) else ("Yapılandırılmış" if openai_connected else "Yapılandırılmamış"),
                "policy_summary_tr": (
                    "Yalnızca açık kullanıcı seçimi ve tanımlı bütçe sınırı içinde çalışır; "
                    "gönderilen sohbet metni OpenAI API uç noktasına iletilir."
                ),
            },
            {
                "id": "openrouter_free",
                "name": "OpenRouter (:free · Ücretsiz)",
                "category": "ai_provider",
                "connected": openrouter_free_connected,
                "active": (active_chat == "openai_api" and api_service == "openrouter_free" and openrouter_free_connected)
                or (bool(v.get("freeQuotaSaverEnabled")) and openrouter_free_connected),
                "cloud_data_leaves_device": True,
                "status_tr": "Etkin (:free · data_collection: deny)" if openrouter_free_connected else "Yapılandırılmamış",
                "policy_summary_tr": (
                    "Yalnızca `:free` modellerini `data_collection: deny` ve `max_price: 0` sınırlarıyla "
                    "kullanır; yine de istem metni bulut yönlendiricisi olan OpenRouter üzerinden geçer."
                ),
            },
            {
                "id": "web_search",
                "name": "Web Arama Servisleri",
                "category": "search",
                "connected": search_active,
                "active": search_active,
                "cloud_data_leaves_device": True,
                "status_tr": (
                    f"Etkin ({', '.join(configured_search) if configured_search else 'SearXNG: ' + endpoint_label})"
                    if search_active
                    else "Devre dışı"
                ),
                "policy_summary_tr": (
                    "İnternet araması gerektiğinde yalnızca hassas verilerden arındırılmış arama sorgusu "
                    "seçili arama motoruna gönderilir; yerel belgeler veya hafıza gönderilmez."
                ),
            },
            {
                "id": "local_voice_media",
                "name": "Ses ve Medya Motorları",
                "category": "media_voice",
                "connected": True,
                "active": bool(v.get("voiceEnabled", True)),
                "cloud_data_leaves_device": cloud_voice_active,
                "status_tr": (
                    f"Karma/Bulut etkin (TTS: {tts_engine}, STT: {stt_engine})"
                    if cloud_voice_active
                    else f"Yalnız yerel (TTS: {tts_engine}, STT: {stt_engine})"
                ),
                "policy_summary_tr": (
                    "Bulut ses motoru seçili olduğundan ses/metin sentezi ilgili bulut API'sine gider; "
                    "yerel Piper/Pocket ve yerel Whisper seçiliyse ses verisi cihaz dışına çıkmaz."
                    if cloud_voice_active
                    else "Piper/Pocket TTS ve yerel Whisper STT tamamen bu cihazda çalışır; ses dosyası buluta gönderilmez."
                ),
            },
        ]
        return providers

    def _build_local_only_data(
        self,
        mem_info: dict[str, Any],
        learn_info: dict[str, Any],
        hub_info: dict[str, Any],
        ev_info: dict[str, Any],
        rollback_stats: dict[str, Any],
    ) -> list[dict[str, Any]]:
        quarantine_dir = self._quarantine_dir()
        quarantine_bytes = _dir_size_bytes(quarantine_dir)
        quarantine_count = 0
        if quarantine_dir.is_dir() and not quarantine_dir.is_symlink():
            try:
                quarantine_count = sum(1 for p in quarantine_dir.iterdir() if not p.is_symlink())
            except OSError:
                quarantine_count = 0

        v = self.preferences.values
        tts_engine = str(v.get("ttsEngine") or "pocket")
        stt_engine = str(v.get("sttEngine") or "local")

        return [
            {
                "id": "personal_memory",
                "title_tr": "Kişisel Hafıza Veritabanı (memory.sqlite3)",
                "storage_scope_tr": "Yalnız bu cihazda",
                "exists": mem_info["exists"],
                "size_bytes": mem_info["size_bytes"],
                "size_display": _format_bytes(mem_info["size_bytes"]),
                "path_masked": mask_home_path(self._memory_db_path(), real_home=self._real_home),
                "detail_tr": f"{mem_info['memory_count']} hafıza notu · 0o600 izinli yerel SQLite.",
            },
            {
                "id": "conversation_history",
                "title_tr": "Konuşma Geçmişi",
                "storage_scope_tr": "Yalnız bu cihazda",
                "exists": mem_info["exists"] and mem_info["conversation_count"] > 0,
                "size_bytes": mem_info["size_bytes"],
                "size_display": f"{mem_info['conversation_count']} sohbet / {mem_info['message_count']} mesaj",
                "path_masked": mask_home_path(self._memory_db_path(), real_home=self._real_home),
                "detail_tr": "Ekran görüntüsü içeren hassas turlar geçmişe metin olarak yazılmaz.",
            },
            {
                "id": "learning_db",
                "title_tr": "Öğrenme Veritabanı (learning.sqlite3)",
                "storage_scope_tr": "Yalnız bu cihazda",
                "exists": learn_info["exists"],
                "size_bytes": learn_info["size_bytes"],
                "size_display": _format_bytes(learn_info["size_bytes"]),
                "path_masked": mask_home_path(self._learning_db_path(), real_home=self._real_home),
                "detail_tr": f"{learn_info['lesson_count']} ders, {learn_info['episode_count']} kayıt · Kişisel hafızadan ayrıdır.",
            },
            {
                "id": "guardian_quarantine_events",
                "title_tr": "Muhafız Karantina ve Olay Kayıtları",
                "storage_scope_tr": "Yalnız bu cihazda",
                "exists": quarantine_bytes > 0 or ev_info["exists"],
                "size_bytes": quarantine_bytes + ev_info["size_bytes"],
                "size_display": _format_bytes(quarantine_bytes + ev_info["size_bytes"]),
                "path_masked": mask_home_path(self._events_db_path(), real_home=self._real_home),
                "detail_tr": f"{quarantine_count} karantina kaydı · {ev_info['event_count']} maskeli işlem olayı.",
            },
            {
                "id": "knowledge_hub_fts5",
                "title_tr": "Kişisel Bilgi Merkezi FTS5 İndeksi",
                "storage_scope_tr": "Yalnız bu cihazda",
                "exists": hub_info["exists"],
                "size_bytes": hub_info["size_bytes"],
                "size_display": _format_bytes(hub_info["size_bytes"]),
                "path_masked": mask_home_path(self._knowledge_db_path(), real_home=self._real_home),
                "detail_tr": f"{hub_info['root_count']} klasör, {hub_info['document_count']} yerel belge indeksi (gizli dosyalar/anahtarlar dışlanır).",
            },
            {
                "id": "kwallet_secrets",
                "title_tr": "KWallet / Sistem Anahtarlığı Sırları",
                "storage_scope_tr": "Yalnız bu cihazda (şifreli sistem deposu)",
                "exists": True,
                "size_bytes": 0,
                "size_display": "Şifreli KWallet",
                "path_masked": "secret-tool / KWallet (düz metin dosya yok)",
                "detail_tr": "API anahtarları ve erişim belirteçleri asla ayar dosyasına veya günlüklere yazılmaz.",
            },
            {
                "id": "local_voice",
                "title_tr": "Yerel Ses İşleme (Piper / Pocket / Whisper)",
                "storage_scope_tr": "Yalnız bu cihazda",
                "exists": True,
                "size_bytes": 0,
                "size_display": f"TTS: {tts_engine} · STT: {stt_engine}",
                "path_masked": "Geçici RAM tamponu (kalıcı ses kaydı yok)",
                "detail_tr": "Ses kayıtları kalıcı dosya olarak saklanmaz; yerel motorlarda cihaz dışına çıkmaz.",
            },
            {
                "id": "rollback_backups",
                "title_tr": "Güvenli Geri Alma Yedekleri",
                "storage_scope_tr": "Yalnız bu cihazda (0o700/0o600)",
                "exists": rollback_stats["total_entries"] > 0,
                "size_bytes": rollback_stats["total_bytes"],
                "size_display": rollback_stats["size_display"],
                "path_masked": rollback_stats["path_masked"],
                "detail_tr": f"{rollback_stats['total_entries']} işlem kaydı ({rollback_stats['can_rollback_count']} doğrudan geri alınabilir).",
            },
        ]

    def _build_external_data_categories(self, providers: list[dict[str, Any]]) -> dict[str, Any]:
        v = self.preferences.values
        active_cloud_names = [
            p["name"] for p in providers if p.get("cloud_data_leaves_device") and (p.get("active") or p.get("connected"))
        ]
        any_external_active = bool(active_cloud_names)

        can_be_sent = [
            {
                "id": "chat_turn_context",
                "title_tr": "Sohbet mesajları ve seçili tur bağlamı",
                "when_tr": "Etkin bir dış yapay zekâ sağlayıcısına (Codex, Antigravity ACP, OpenAI API, OpenRouter) mesaj gönderdiğinizde.",
                "active": any(p["category"] == "ai_provider" and p["connected"] for p in providers),
            },
            {
                "id": "explicit_files_and_screen",
                "title_tr": "Açıkça eklenen dosya veya ekran görüntüsü özeti",
                "when_tr": "Sohbete dosya eklediğinizde veya KDE Portal onaylı ekran paylaşımı açıkken soru sorduğunuzda (parola/Polkit pencerelerinde otomatik engellenir).",
                "active": bool(v.get("screenSharingAllowed", True)),
            },
            {
                "id": "web_search_query",
                "title_tr": "Web araması sorgusu (yalnız sorgu metni)",
                "when_tr": "Güncel internet/haber araması tetiklendiğinde; TCKN, IBAN, telefon ve sır desenleri dışarı çıkmadan maskelenir.",
                "active": any(p["id"] == "web_search" and p["active"] for p in providers),
            },
            {
                "id": "numeric_system_metrics",
                "title_tr": "Sistem ölçümlerinin sayısal özeti",
                "when_tr": "Yalnızca 'Sistem ölçümlerinin sayısal özetini modele gönder' tercihi açık olduğunda.",
                "active": bool(v.get("shareMetrics", False)),
            },
            {
                "id": "cloud_voice_optional",
                "title_tr": "Bulut ses sentezi veya konuşma tanıma",
                "when_tr": "Yalnızca Chirp3 TTS veya harici STT API'si açıkça seçilip yapılandırıldığında (varsayılan yereldir).",
                "active": any(p["id"] == "local_voice_media" and p["cloud_data_leaves_device"] for p in providers),
            },
        ]

        never_sent = [
            {
                "id": "kwallet_secrets",
                "title_tr": "KWallet / sistem anahtarlığındaki sırlar ve API anahtarları",
                "detail_tr": "Kimlik deposundaki ham anahtarlar modele, sohbete veya günlüklere asla aktarılmaz.",
            },
            {
                "id": "browser_cookies_passwords",
                "title_tr": "Tarayıcı ham çerezleri, oturum verileri ve parola depoları",
                "detail_tr": "Firefox, Brave, Chromium çerez/oturum ve parola dosyaları kesin olarak dışlanır.",
            },
            {
                "id": "sensitive_dotfiles",
                "title_tr": ".env, .ssh, .gnupg ve özel anahtar dosyaları (*.pem, *.key, *.kdbx)",
                "detail_tr": "Güvenlik sınırı bu yolların okunmasını, indekslenmesini ve dışarı gönderilmesini engeller.",
            },
            {
                "id": "full_indexed_folders",
                "title_tr": "Kişisel Bilgi Merkezi'ndeki yerel klasörlerin tamamı",
                "detail_tr": "İndekslenen klasörler yalnızca bu cihazdaki FTS5 veritabanında kalır; toplu bulut yüklemesi yapılmaz.",
            },
            {
                "id": "portal_and_polkit",
                "title_tr": "KDE Portal geri yükleme belirteçleri ve Polkit/sistem parolaları",
                "detail_tr": "Sistem yetkilendirme parolaları Yaver'e veya hiçbir dış sağlayıcıya aktarılmaz.",
            },
        ]

        if any_external_active:
            honest_summary = (
                "Dürüst veri akışı özeti: Şu anda bağlı/etkin dış servisler mevcut "
                f"({', '.join(active_cloud_names[:4])}). Sohbet ve internet araması turlarında yalnızca "
                "gerekli metin/sorgu bu servislere gider; kişisel hafıza veritabanı, KWallet sırları, "
                "tarayıcı çerezleri, .ssh/.env dosyaları ve yerel indeksli klasörlerin tamamı yalnızca bu cihazda kalır."
            )
        else:
            honest_summary = (
                "Dürüst veri akışı özeti: Şu anda etkin bağlı bir dış bulut yapay zekâ sağlayıcısı görünmüyor. "
                "Yine de ileride bir bulut sağlayıcısı veya web araması etkinleştirildiğinde yalnızca ilgili "
                "sohbet/arama sorgusu dışarı gider; sırlar ve yerel veritabanları bu cihazda kalır."
            )

        return {
            "any_external_provider_active": any_external_active,
            "active_external_providers": active_cloud_names,
            "honest_summary_tr": honest_summary,
            "can_be_sent": can_be_sent,
            "never_sent": never_sent,
        }

    def _build_permissions(
        self,
        portal_info: dict[str, Any],
        mem_info: dict[str, Any],
        learn_info: dict[str, Any],
        hub_info: dict[str, Any],
    ) -> list[dict[str, Any]]:
        v = self.preferences.values
        screen_allowed = bool(v.get("screenSharingAllowed", True))
        screen_active = screen_allowed or portal_info["has_tokens"]
        portal_scope_str = (
            ", ".join(portal_info["scopes"])
            if portal_info["scopes"]
            else "Kayıtlı KDE Portal geri yükleme belirteci yok"
        )

        voice_active = bool(v.get("voiceEnabled", True)) or bool(v.get("wakeWordEnabled", False))
        wake_active = bool(v.get("wakeWordEnabled", False))

        mode_val = str(v.get("selectedMode") or "Sadece Öneri")
        is_root_mode = mode_val == "Root"

        mem_learn_active = bool(mem_info["memory_enabled"] or learn_info["enabled"])
        hub_active = hub_info["root_count"] > 0 or hub_info["document_count"] > 0

        return [
            {
                "id": "screen_portal",
                "title_tr": "Ekran Paylaşımı ve KDE Uzaktan Denetim",
                "active": screen_active,
                "status_tr": (
                    f"İzinli · {portal_info['token_count']} kayıtlı Portal belirteci"
                    if portal_info["has_tokens"]
                    else ("İzinli (kayıtlı belirteç yok)" if screen_allowed else "Kapalı")
                ),
                "risk_level": "high" if portal_info["has_tokens"] else ("medium" if screen_allowed else "low"),
                "detail_tr": f"Kapsam: {portal_scope_str}. Belirteç içerikleri asla gösterilmez.",
                "token_count": portal_info["token_count"],
                "scopes": portal_info["scopes"],
                "can_revoke": screen_active,
                "revoke_label_tr": "İzni İptal Et",
                "revoke_warning_tr": "Kayıtlı yerel KDE Portal geri yükleme belirteçleri silinecek ve ekran paylaşımı kapatılacak.",
            },
            {
                "id": "voice_wake",
                "title_tr": "Mikrofon ve Uyandırma Sözcüğü",
                "active": voice_active,
                "status_tr": (
                    "Uyandırma sözcüğü aktif"
                    if wake_active
                    else ("Sesli asistan açık (uyandırma kapalı)" if voice_active else "Kapalı")
                ),
                "risk_level": "medium" if wake_active else "low",
                "detail_tr": (
                    f"STT motoru: {v.get('sttEngine', 'local')} · "
                    f"Uyandırma hassasiyeti: {v.get('wakeWordSensitivity', 0.50)}."
                ),
                "can_revoke": voice_active,
                "revoke_label_tr": "İzni İptal Et",
                "revoke_warning_tr": "Uyandırma sözcüğü ve mikrofon dinleme tercihi hemen kapatılacak.",
            },
            {
                "id": "root_mode",
                "title_tr": "Dosya Erişimi ve Yetki Modu",
                "active": is_root_mode,
                "status_tr": "Tam Yetki (Root)" if is_root_mode else "Sadece Öneri (Salt Okunur)",
                "risk_level": "high" if is_root_mode else "low",
                "detail_tr": (
                    "Tam Yetki modunda bile paket, sistem ve kritik işlemler ayrı açık onay ve Polkit ister."
                    if is_root_mode
                    else "Salt okunur güvenli mod: sistemde veya dosyalarda otomatik değişiklik yapılmaz."
                ),
                "can_revoke": is_root_mode,
                "revoke_label_tr": "Sadece Öneri Moduna Çek",
                "revoke_warning_tr": "Yetki modu güvenli 'Sadece Öneri' (salt okunur) moduna çekilecek ve otomatik uygulama açma kapatılacak.",
            },
            {
                "id": "memory_learning",
                "title_tr": "Kişisel Hafıza ve Öğrenme",
                "active": mem_learn_active,
                "status_tr": (
                    f"Aktif (Hafıza: {'Açık' if mem_info['memory_enabled'] else 'Duraklatıldı'}, "
                    f"Öğrenme: {'Açık' if learn_info['enabled'] else 'Duraklatıldı'})"
                    if mem_learn_active
                    else "Duraklatıldı (mevcut kayıtlar korunur)"
                ),
                "risk_level": "low",
                "detail_tr": (
                    f"{mem_info['memory_count']} hafıza notu, {learn_info['lesson_count']} öğrenme dersi yerelde saklı."
                ),
                "can_revoke": mem_learn_active,
                "revoke_label_tr": "Yeni Kaydı Duraklat",
                "revoke_warning_tr": "Yeni hafıza ve öğrenme kaydı duraklatılacak; mevcut kişisel kayıtlarınız SİLİNMEZ.",
            },
            {
                "id": "knowledge_index",
                "title_tr": "Kişisel Bilgi Merkezi İndeksi",
                "active": hub_active,
                "status_tr": f"{hub_info['root_count']} klasör / {hub_info['document_count']} belge indeksli"
                if hub_active
                else "İndekslenmiş klasör yok",
                "risk_level": "low",
                "detail_tr": "Yalnız açıkça eklenen kullanıcı klasörleri yerel SQLite FTS5 ile indekslenir.",
                "can_revoke": hub_active or hub_info["exists"],
                "revoke_label_tr": "İndeksi Temizle",
                "revoke_warning_tr": "Yerel Bilgi Merkezi FTS5 indeksi temizlenecek; disk üzerindeki gerçek belgeleriniz etkilenmez.",
            },
        ]

    def _build_sharing_preferences(self) -> dict[str, Any]:
        v = self.preferences.values
        tts_engine = str(v.get("ttsEngine") or "pocket")
        stt_engine = str(v.get("sttEngine") or "local")
        voice_mode = "bulut" if (tts_engine == "chirp3" or stt_engine != "local") else "yerel"
        search_disabled = set(v.get("searchDisabledProviders") or [])
        web_research_enabled = (
            bool(v.get("braveConfigured"))
            or bool(v.get("serperConfigured"))
            or bool(v.get("exaConfigured"))
            or bool(v.get("tavilyConfigured"))
            or ("searxng" not in search_disabled)
        )

        items = [
            {
                "key": "freeQuotaSaverEnabled",
                "label_tr": "Ücretsiz kota koruyucu (basit turları ücretsiz hatta yönlendir)",
                "enabled": bool(v.get("freeQuotaSaverEnabled", False)),
                "value_tr": "Açık" if v.get("freeQuotaSaverEnabled") else "Kapalı",
            },
            {
                "key": "webResearchEnabled",
                "label_tr": "Web araştırması",
                "enabled": web_research_enabled,
                "value_tr": f"Açık (sağlayıcı: {v.get('searchProvider', 'auto')})" if web_research_enabled else "Kapalı",
            },
            {
                "key": "backgroundResearchEnabled",
                "label_tr": "Arka plan araştırması",
                "enabled": bool(v.get("backgroundResearchEnabled", True)),
                "value_tr": (
                    f"Açık (her {int(v.get('backgroundResearchInterval', 60))} dk)"
                    if v.get("backgroundResearchEnabled", True)
                    else "Kapalı"
                ),
            },
            {
                "key": "voiceCloudOrLocal",
                "label_tr": "Ses işleme tercihi (yerel / bulut)",
                "enabled": voice_mode == "yerel",
                "value_tr": f"Yerel ({tts_engine} / {stt_engine})" if voice_mode == "yerel" else f"Bulut ({tts_engine} / {stt_engine})",
            },
            {
                "key": "desktopNotifications",
                "label_tr": "Proaktif ve masaüstü bildirimleri",
                "enabled": bool(v.get("desktopNotifications", True)),
                "value_tr": "Açık (hassas içerik maskelenir)" if v.get("desktopNotifications", True) else "Kapalı",
            },
            {
                "key": "startupBriefingEnabled",
                "label_tr": "Sabah brifingi",
                "enabled": bool(v.get("startupBriefingEnabled", False)),
                "value_tr": (
                    f"Açık ({v.get('startupBriefingFrequency', 'once_daily')})"
                    if v.get("startupBriefingEnabled", False)
                    else "Kapalı"
                ),
            },
            {
                "key": "shareMetrics",
                "label_tr": "Sayısal sistem ölçüm özeti paylaşımı",
                "enabled": bool(v.get("shareMetrics", False)),
                "value_tr": "Açık" if v.get("shareMetrics", False) else "Kapalı",
            },
        ]
        return {
            "freeQuotaSaverEnabled": bool(v.get("freeQuotaSaverEnabled", False)),
            "webResearchEnabled": web_research_enabled,
            "backgroundResearchEnabled": bool(v.get("backgroundResearchEnabled", True)),
            "backgroundResearchInterval": int(v.get("backgroundResearchInterval", 60)),
            "voiceMode": voice_mode,
            "ttsEngine": tts_engine,
            "sttEngine": stt_engine,
            "desktopNotifications": bool(v.get("desktopNotifications", True)),
            "startupBriefingEnabled": bool(v.get("startupBriefingEnabled", False)),
            "startupBriefingFrequency": str(v.get("startupBriefingFrequency") or "once_daily"),
            "shareMetrics": bool(v.get("shareMetrics", False)),
            "screenSharingAllowed": bool(v.get("screenSharingAllowed", True)),
            "locationUseAllowed": bool(v.get("locationUseAllowed", True)),
            "autoLocation": bool(v.get("autoLocation", False)),
            "items": items,
        }

    def _build_retention_policies(
        self,
        mem_info: dict[str, Any],
        ev_info: dict[str, Any],
        rollback_stats: dict[str, Any],
    ) -> dict[str, Any]:
        cache_path = self._research_cache_path()
        cache_bytes = _file_with_wal_size(cache_path)
        extra_cache_dir = self.runtime_dir / "cache"
        if extra_cache_dir.is_dir() and not extra_cache_dir.is_symlink():
            cache_bytes += _dir_size_bytes(extra_cache_dir)

        quarantine_bytes = _dir_size_bytes(self._quarantine_dir())
        rollback_bytes = int(rollback_stats["total_bytes"])

        cleanup_actions = [
            {
                "id": "clear_cache",
                "title_tr": "Araştırma ve geçici önbelleği temizle",
                "detail_tr": f"Geçici araştırma/hava durumu önbelleği ({_format_bytes(cache_bytes)}). Kişisel hafıza etkilenmez.",
                "size_bytes": cache_bytes,
                "size_display": _format_bytes(cache_bytes),
                "available": cache_bytes > 0,
            },
            {
                "id": "clear_search_history",
                "title_tr": "İşlem ve arama olay günlüğünü temizle",
                "detail_tr": f"{ev_info['event_count']} yerel olay kaydı ({_format_bytes(ev_info['size_bytes'])}). Kişisel hafıza ve sohbetler etkilenmez.",
                "size_bytes": ev_info["size_bytes"],
                "size_display": _format_bytes(ev_info["size_bytes"]),
                "available": ev_info["event_count"] > 0,
            },
            {
                "id": "prune_rollbacks",
                "title_tr": "Tamamlanmış eski geri alma yedeklerini buda",
                "detail_tr": f"Toplam {rollback_stats['total_entries']} geri alma kaydı ({rollback_stats['size_display']}). Aktif geri alınabilir yedekler korunur.",
                "size_bytes": rollback_bytes,
                "size_display": rollback_stats["size_display"],
                "available": rollback_stats["total_entries"] > 0,
            },
        ]

        return {
            "conversation_count": mem_info["conversation_count"],
            "memory_note_count": mem_info["memory_count"],
            "event_log_count": ev_info["event_count"],
            "event_log_bytes": ev_info["size_bytes"],
            "event_log_display": _format_bytes(ev_info["size_bytes"]),
            "cache_bytes": cache_bytes,
            "cache_display": _format_bytes(cache_bytes),
            "quarantine_bytes": quarantine_bytes,
            "quarantine_display": _format_bytes(quarantine_bytes),
            "rollback_bytes": rollback_bytes,
            "rollback_display": rollback_stats["size_display"],
            "rollback_count": rollback_stats["total_entries"],
            "cleanup_actions": cleanup_actions,
        }

    # ---- Public API ----

    def summary(self) -> dict[str, Any]:
        """Generate the full 7-category transparent Privacy Center report (0 secrets, `~` masked)."""
        portal_info = self._inspect_portal_tokens()
        mem_info = self._inspect_memory_db()
        learn_info = self._inspect_learning_db()
        hub_info = self._inspect_knowledge_hub()
        ev_info = self._inspect_events_db()
        rb = RollbackManager(self.runtime_dir, real_home=self._real_home, enforce_isolation=False)
        rollback_stats = rb.storage_stats()

        connected_providers = self._build_connected_providers()
        local_only_data = self._build_local_only_data(mem_info, learn_info, hub_info, ev_info, rollback_stats)
        external_data_categories = self._build_external_data_categories(connected_providers)
        permissions = self._build_permissions(portal_info, mem_info, learn_info, hub_info)
        sharing_preferences = self._build_sharing_preferences()
        retention_policies = self._build_retention_policies(mem_info, ev_info, rollback_stats)

        revoke_options = [
            {
                "id": p["id"],
                "title_tr": p["title_tr"],
                "can_revoke": p["can_revoke"],
                "revoke_label_tr": p["revoke_label_tr"],
                "revoke_warning_tr": p["revoke_warning_tr"],
            }
            for p in permissions
        ]

        raw = {
            "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "connected_providers": connected_providers,
            "local_only_data": local_only_data,
            "external_data_categories": external_data_categories,
            "permissions": permissions,
            "sharing_preferences": sharing_preferences,
            "retention_policies": retention_policies,
            "revoke_options": revoke_options,
        }
        return _sanitize_value(raw, real_home=self._real_home)

    def revoke_permission(self, perm_id: str) -> dict[str, Any]:
        """Revoke or safely pause a specific permission without destroying unrelated user data."""
        pid = str(perm_id or "").strip()
        if pid == "mode_file_access":
            pid = "root_mode"

        if pid == "screen_portal":
            removed_files: list[str] = []
            if self.portal_dir.is_dir() and not self.portal_dir.is_symlink():
                for fname, _ in _PORTAL_TOKEN_FILES:
                    fpath = self.portal_dir / fname
                    if fpath.is_symlink():
                        continue
                    if fpath.is_file():
                        try:
                            fpath.unlink()
                            removed_files.append(fname)
                        except OSError:
                            continue
            self.preferences.set(screenSharingAllowed=False)
            return _sanitize_value(
                {
                    "ok": True,
                    "perm_id": "screen_portal",
                    "removed_token_files": len(removed_files),
                    "message_tr": (
                        f"Ekran paylaşımı kapatıldı ve {len(removed_files)} kayıtlı yerel KDE Portal "
                        "geri yükleme belirteci temizlendi."
                        if removed_files
                        else "Ekran paylaşımı kapatıldı (kayıtlı yerel Portal belirteci bulunmadı)."
                    ),
                },
                real_home=self._real_home,
            )

        if pid == "voice_wake":
            self.preferences.set(wakeWordEnabled=False, voiceEnabled=False)
            return {
                "ok": True,
                "perm_id": "voice_wake",
                "message_tr": "Mikrofon dinleme ve uyandırma sözcüğü kapatıldı.",
            }

        if pid == "root_mode":
            self.preferences.set(selectedMode="Sadece Öneri", autoOpenApps=False)
            return {
                "ok": True,
                "perm_id": "root_mode",
                "message_tr": "Yetki modu güvenli 'Sadece Öneri' (salt okunur) moduna çekildi.",
            }

        if pid == "memory_learning":
            # Pause new writes ONLY — never delete existing personal memories or lessons!
            mem_paused = False
            mem_db = self._memory_db_path()
            if mem_db.is_file() and not mem_db.is_symlink():
                try:
                    conn = sqlite3.connect(str(mem_db), timeout=2.0)
                    with conn:
                        conn.execute("UPDATE settings SET enabled = 0 WHERE id = 1")
                    conn.close()
                    mem_paused = True
                except sqlite3.Error:
                    pass

            learn_paused = False
            learn_db = self._learning_db_path()
            if learn_db.is_file() and not learn_db.is_symlink():
                try:
                    conn = connect(learn_db, timeout=2.0)
                    row = conn.execute("SELECT settings_json FROM learning_settings WHERE id = 1").fetchone()
                    if row is not None:
                        data = json.loads(str(row[0] or "{}"))
                        if isinstance(data, dict):
                            data["enabled"] = False
                            with conn:
                                conn.execute(
                                    "UPDATE learning_settings SET settings_json = ?, updated_at = ? WHERE id = 1",
                                    (json.dumps(data, ensure_ascii=False), datetime.now(timezone.utc).timestamp()),
                                )
                            learn_paused = True
                    conn.close()
                except (sqlite3.Error, ValueError):
                    pass

            state = self._read_privacy_state()
            state["memory_learning_paused"] = True
            state["memory_learning_paused_at_utc"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
            self._write_privacy_state(state)

            return {
                "ok": True,
                "perm_id": "memory_learning",
                "memory_db_paused": mem_paused,
                "learning_db_paused": learn_paused,
                "personal_data_preserved": True,
                "message_tr": (
                    "Yeni hafıza ve öğrenme kaydı duraklatıldı. Mevcut kişisel hafıza notlarınız ve "
                    "konuşma geçmişiniz korunmuştur."
                ),
            }

        if pid == "knowledge_index":
            db_path = self._knowledge_db_path()
            if db_path.is_file() and not db_path.is_symlink():
                hub = KnowledgeHub(db_path)
                try:
                    hub.clear_index()
                finally:
                    hub.close()
                return {
                    "ok": True,
                    "perm_id": "knowledge_index",
                    "cleared": True,
                    "message_tr": (
                        "Kişisel Bilgi Merkezi FTS5 indeksi temizlendi. Disk üzerindeki gerçek "
                        "belgeleriniz değiştirilmedi."
                    ),
                }
            return {
                "ok": True,
                "perm_id": "knowledge_index",
                "cleared": False,
                "message_tr": "Temizlenecek Bilgi Merkezi indeksi bulunmadı.",
            }

        return {
            "ok": False,
            "perm_id": pid,
            "error_tr": f"Bilinmeyen izin kimliği: {pid!r}.",
        }

    def run_cleanup(self, action_id: str, *, keep_latest_rollbacks: int = 30) -> dict[str, Any]:
        """Execute one of the retention cleanup actions (`clear_cache`, `clear_search_history`, `prune_rollbacks`)."""
        aid = str(action_id or "").strip()
        if aid == "clear_cache":
            freed = 0
            cache_path = self._research_cache_path()
            if cache_path.is_file() and not cache_path.is_symlink():
                freed += _file_with_wal_size(cache_path)
                for candidate in (cache_path, Path(f"{cache_path}-wal"), Path(f"{cache_path}-shm")):
                    if candidate.is_file() and not candidate.is_symlink():
                        try:
                            candidate.unlink()
                        except OSError:
                            pass
            extra_cache_dir = self.runtime_dir / "cache"
            if extra_cache_dir.is_dir() and not extra_cache_dir.is_symlink():
                freed += _dir_size_bytes(extra_cache_dir)
                try:
                    shutil.rmtree(extra_cache_dir)
                except OSError:
                    pass
            return {
                "ok": True,
                "action_id": "clear_cache",
                "freed_bytes": freed,
                "freed_display": _format_bytes(freed),
                "message_tr": f"Geçici araştırma önbelleği temizlendi ({_format_bytes(freed)} kazanıldı).",
            }

        if aid == "clear_search_history":
            ev_path = self._events_db_path()
            if ev_path.is_file() and not ev_path.is_symlink():
                store = EventStore(self.runtime_dir)
                try:
                    store.clear()
                finally:
                    store.close()
                return {
                    "ok": True,
                    "action_id": "clear_search_history",
                    "message_tr": "Yerel işlem ve arama olay günlüğü temizlendi (kişisel hafıza etkilenmedi).",
                }
            return {
                "ok": True,
                "action_id": "clear_search_history",
                "message_tr": "Temizlenecek olay günlüğü kaydı bulunamadı.",
            }

        if aid == "prune_rollbacks":
            rb = RollbackManager(self.runtime_dir, real_home=self._real_home, enforce_isolation=False)
            res = rb.prune_old_rollbacks(keep_latest=keep_latest_rollbacks, only_completed=True)
            res["action_id"] = "prune_rollbacks"
            return res

        return {
            "ok": False,
            "action_id": aid,
            "error_tr": f"Bilinmeyen temizleme işlemi: {aid!r}.",
        }

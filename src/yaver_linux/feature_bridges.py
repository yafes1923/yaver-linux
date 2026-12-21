"""Modular Qt QObject bridges for Knowledge Hub (Phase 7), Unified Search, Privacy Center, and Safe Rollback."""
from __future__ import annotations

from pathlib import Path
import threading
from typing import Any, Callable

from PySide6.QtCore import QObject, Property, Signal, Slot, Qt


class KnowledgeHubBridge(QObject):
    """Qt bridge exposing local FTS5 KnowledgeHub + UnifiedLocalSearch to QML (`backend.knowledgeHub`)."""

    changed = Signal()
    _opDone = Signal(dict)

    def __init__(
        self,
        runtime_dir: Path,
        *,
        memory_dir: Path | None = None,
        open_conversation_fn: Callable[[str], None] | None = None,
        open_file_fn: Callable[[str], None] | None = None,
        navigate_logs_fn: Callable[[str], None] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._runtime_dir = Path(runtime_dir)
        self._memory_dir = Path(memory_dir) if memory_dir is not None else (self._runtime_dir / "personal")
        self._open_conversation_fn = open_conversation_fn
        self._open_file_fn = open_file_fn
        self._navigate_logs_fn = navigate_logs_fn
        self._hub = None
        self._busy = False
        self._status = ""
        self._stats: dict[str, Any] = {
            "rootCount": 0, "documentCount": 0, "linkCount": 0,
            "excludedCount": 0, "indexSizeBytes": 0, "indexSizeMb": 0.0,
            "lastScannedAt": "", "roots": [],
        }
        self._search_results: list[dict[str, Any]] = []
        self._closed = False
        self._opDone.connect(self._on_op_done, Qt.ConnectionType.QueuedConnection)
        self._refresh_stats_sync()

    def _ensure_hub(self):
        if self._hub is None:
            from .knowledge_hub import KnowledgeHub
            self._hub = KnowledgeHub(self._runtime_dir / "knowledge_hub.sqlite3")
        return self._hub

    def _refresh_stats_sync(self) -> None:
        try:
            db_path = self._runtime_dir / "knowledge_hub.sqlite3"
            if not db_path.is_file() and self._hub is None:
                return
            self._stats = dict(self._ensure_hub().stats())
        except Exception:
            pass

    @Property(bool, notify=changed)
    def busy(self) -> bool:
        return bool(self._busy)

    @Property("QVariantMap", notify=changed)
    def stats(self) -> dict[str, Any]:
        return dict(self._stats)

    @Property("QVariantList", notify=changed)
    def roots(self) -> list[dict[str, Any]]:
        raw = self._stats.get("roots")
        return list(raw) if isinstance(raw, list) else []

    @Property("QVariantList", notify=changed)
    def searchResults(self) -> list[dict[str, Any]]:
        return list(self._search_results)

    @Property(str, notify=changed)
    def status(self) -> str:
        return str(self._status or "")

    def _run_bg(self, fn: Callable[[], dict[str, Any]], *, name: str) -> None:
        if self._closed or self._busy:
            return
        self._busy = True
        self.changed.emit()

        def _worker() -> None:
            try:
                res = fn()
                if not isinstance(res, dict):
                    res = {}
            except Exception as exc:
                res = {"status": f"İşlem tamamlanamadı ({type(exc).__name__}): {exc}"}
            if not self._closed:
                self._opDone.emit(res)

        threading.Thread(target=_worker, name=name, daemon=True).start()

    def _on_op_done(self, payload: dict[str, Any]) -> None:
        self._busy = False
        if "stats" in payload and isinstance(payload["stats"], dict):
            self._stats = dict(payload["stats"])
        if "results" in payload and isinstance(payload["results"], list):
            self._search_results = list(payload["results"])
        if "status" in payload:
            self._status = str(payload.get("status") or "")
        self.changed.emit()

    @Slot(str)
    def addFolder(self, folder_path: str) -> None:
        raw = str(folder_path or "").strip()
        if not raw:
            self._status = "Lütfen geçerli bir klasör yolu girin."
            self.changed.emit()
            return

        def _job() -> dict[str, Any]:
            hub = self._ensure_hub()
            res = hub.index_folder(raw)
            st = hub.stats()
            if isinstance(res, dict):
                if not res.get("ok", True):
                    return {"stats": st, "status": str(res.get("error") or res.get("message_tr") or "Klasör indekslenemedi.")}
                added = int(res.get("indexed", res.get("added", 0)) or 0)
                skipped = int(res.get("skipped_unchanged", 0) or 0)
                excl = int(res.get("excluded", res.get("excluded_secret_or_hidden", 0)) or 0)
            else:
                added = int(getattr(res, "added", 0) or 0) + int(getattr(res, "updated", 0) or 0)
                skipped = int(getattr(res, "skipped_unchanged", 0) or 0)
                excl = int(getattr(res, "excluded_secret_or_hidden", 0) or 0)
            return {
                "stats": st,
                "status": f"Klasör indekslendi: {added} güncel/yeni, {skipped} değişmemiş, {excl} gizli/korumalı dosya hariç tutuldu.",
            }

        self._run_bg(_job, name="yaver-kh-add")

    @Slot()
    def pickFolder(self) -> None:
        try:
            from PySide6.QtWidgets import QFileDialog
            chosen = QFileDialog.getExistingDirectory(None, "Bilgi Merkezi için klasör seçin")
            if chosen:
                self.addFolder(chosen)
        except Exception as exc:
            self._status = f"Klasör seçici açılamadı ({type(exc).__name__})."
            self.changed.emit()

    @Slot(str)
    def removeFolder(self, folder_path: str) -> None:
        raw = str(folder_path or "").strip()
        if not raw:
            return

        def _job() -> dict[str, Any]:
            hub = self._ensure_hub()
            hub.remove_folder(raw)
            return {"stats": hub.stats(), "status": "Klasör indeksten kaldırıldı (diskteki dosyalar korundu)."}

        self._run_bg(_job, name="yaver-kh-remove")

    @Slot()
    def syncAll(self) -> None:
        def _job() -> dict[str, Any]:
            hub = self._ensure_hub()
            reports = hub.sync_all()
            st = hub.stats()
            if isinstance(reports, dict):
                indexed = int(reports.get("indexed", 0) or 0)
                removed = int(reports.get("removed", 0) or 0)
            else:
                indexed = sum(int(getattr(r, "added", 0) or 0) + int(getattr(r, "updated", 0) or 0) for r in (reports or []))
                removed = sum(int(getattr(r, "removed", 0) or 0) for r in (reports or []))
            return {
                "stats": st,
                "status": f"İndeks yenilendi: {indexed} güncellendi, {removed} silinen temizlendi.",
            }

        self._run_bg(_job, name="yaver-kh-sync")

    @Slot()
    def clearIndex(self) -> None:
        def _job() -> dict[str, Any]:
            hub = self._ensure_hub()
            hub.clear_index()
            return {"stats": hub.stats(), "results": [], "status": "Yerel Bilgi Merkezi indeksi temizlendi (diskteki dosyalar korundu)."}

        self._run_bg(_job, name="yaver-kh-clear")

    @Slot(str, str, str, str, str)
    def search(
        self,
        query: str = "",
        kind: str = "all",
        date_from: str = "",
        date_to: str = "",
        task_status: str = "",
    ) -> None:
        q = str(query or "").strip()
        k = str(kind or "all").strip() or "all"
        df = str(date_from or "").strip()
        dt = str(date_to or "").strip()
        ts = str(task_status or "").strip()

        def _job() -> dict[str, Any]:
            from .conversation_search import UnifiedLocalSearch
            hub = self._hub if self._hub is not None else (
                self._ensure_hub() if (self._runtime_dir / "knowledge_hub.sqlite3").is_file() else None
            )
            searcher = UnifiedLocalSearch(
                profile_dir=self._runtime_dir,
                memory_db=self._memory_dir / "memory.sqlite3",
                knowledge_hub=hub,
            )
            items = searcher.search(
                q,
                kind=k,
                date_from=df or None,
                date_to=dt or None,
                task_status=ts or None,
                limit=40,
            )
            return {
                "results": items,
                "status": f"{len(items)} sonuç bulundu." if items else "Eşleşen yerel kayıt bulunamadı.",
            }

        self._run_bg(_job, name="yaver-kh-search")

    @Slot("QVariantMap")
    def openSearchResult(self, result: dict[str, Any]) -> None:
        if not isinstance(result, dict):
            return
        target = result.get("target") if isinstance(result.get("target"), dict) else {}
        t_type = str(target.get("type") or result.get("kind") or "")
        if t_type == "conversation":
            cid = str(target.get("conversation_id") or "")
            if cid and callable(self._open_conversation_fn):
                self._open_conversation_fn(cid)
        elif t_type == "document":
            fp = str(target.get("file_path") or "")
            if fp and callable(self._open_file_fn):
                self._open_file_fn(fp)
        elif t_type == "task":
            cid = str(target.get("conversation_id") or "")
            if cid and callable(self._open_conversation_fn):
                self._open_conversation_fn(cid)
            elif callable(self._navigate_logs_fn):
                self._navigate_logs_fn(str(target.get("task_id") or target.get("checkpoint_id") or ""))

    def close(self) -> None:
        self._closed = True
        if self._hub is not None:
            try:
                self._hub.close()
            except Exception:
                pass
            self._hub = None


class PrivacyRollbackBridge(QObject):
    """Qt bridge exposing PrivacyCenterService and RollbackManager to QML (`backend.privacyRollback`)."""

    changed = Signal()

    def __init__(
        self,
        runtime_dir: Path,
        *,
        preferences=None,
        memory_dir: Path | None = None,
        on_revoke_portal: Callable[[], None] | None = None,
        on_revoke_root_mode: Callable[[], None] | None = None,
        on_preferences_updated: Callable[[], None] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._runtime_dir = Path(runtime_dir)
        self._preferences = preferences
        self._memory_dir = Path(memory_dir) if memory_dir is not None else (self._runtime_dir / "personal")
        self._on_revoke_portal = on_revoke_portal
        self._on_revoke_root_mode = on_revoke_root_mode
        self._on_preferences_updated = on_preferences_updated
        self._status = ""
        self._summary: dict[str, Any] = {}
        self._entries: list[dict[str, Any]] = []
        self._loaded = False

    def _ensure_loaded(self) -> None:
        if not self._loaded:
            self._loaded = True
            self._load_state()

    def _load_state(self) -> None:
        try:
            self._summary = dict(self._service().summary())
        except Exception:
            self._summary = {}
        try:
            self._entries = list(self._rollback_mgr().list_entries(limit=100))
        except Exception:
            self._entries = []

    def _service(self):
        from .privacy_center import PrivacyCenterService
        return PrivacyCenterService(
            self._runtime_dir,
            preferences=self._preferences,
            memory_dir=self._memory_dir,
        )

    def _rollback_mgr(self):
        from .rollback_manager import RollbackManager
        return RollbackManager(self._runtime_dir / "rollbacks")

    @Property("QVariantMap", notify=changed)
    def privacySummary(self) -> dict[str, Any]:
        self._ensure_loaded()
        return dict(self._summary)

    @Property("QVariantList", notify=changed)
    def rollbackEntries(self) -> list[dict[str, Any]]:
        self._ensure_loaded()
        return list(self._entries)

    @Property(str, notify=changed)
    def privacyRollbackStatus(self) -> str:
        return str(self._status or "")

    @Slot()
    def refreshPrivacyRollback(self) -> None:
        self._loaded = True
        self._load_state()
        self.changed.emit()

    @Slot(str)
    def revokePrivacyPermission(self, perm_id: str) -> None:
        pid = str(perm_id or "").strip()
        if not pid:
            return
        try:
            if pid == "screen_portal" and callable(self._on_revoke_portal):
                self._on_revoke_portal()
            res = self._service().revoke_permission(pid)
            if pid == "root_mode" and callable(self._on_revoke_root_mode):
                self._on_revoke_root_mode()
            if callable(self._on_preferences_updated):
                self._on_preferences_updated()
            self._status = str(res.get("message_tr") or ("İzin iptal edildi." if res.get("ok") else "İzin iptal edilemedi."))
        except Exception as exc:
            self._status = f"İzin iptali tamamlanamadı ({type(exc).__name__})."
        self.refreshPrivacyRollback()

    @Slot(str)
    def runPrivacyCleanup(self, action_id: str) -> None:
        aid = str(action_id or "").strip()
        if not aid:
            return
        try:
            res = self._service().run_cleanup(aid)
            self._status = str(res.get("message_tr") or ("Temizlik tamamlandı." if res.get("ok") else "Temizlik yapılamadı."))
        except Exception as exc:
            self._status = f"Temizlik tamamlanamadı ({type(exc).__name__})."
        self.refreshPrivacyRollback()

    @Slot(str, bool, bool)
    def rollbackEntry(self, tx_id: str, approved: bool = False, allow_overwrite_external: bool = False) -> None:
        tid = str(tx_id or "").strip()
        if not tid:
            return
        try:
            res = self._rollback_mgr().rollback_entry(
                tid,
                approved=bool(approved),
                allow_overwrite_external=bool(allow_overwrite_external),
            )
            self._status = str(res.get("message_tr") or ("İşlem geri alındı." if res.get("ok") else "İşlem geri alınamadı."))
        except Exception as exc:
            self._status = f"Geri alma tamamlanamadı ({type(exc).__name__})."
        self.refreshPrivacyRollback()

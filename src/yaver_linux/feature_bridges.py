"""Modular Qt QObject bridges for Knowledge Hub (Phase 7), Unified Search, Privacy Center, and Safe Rollback."""
from __future__ import annotations

from pathlib import Path
import json
import os
import threading
from typing import Any, Callable

from PySide6.QtCore import (
    QCoreApplication,
    QFileSystemWatcher,
    QObject,
    Property,
    QTimer,
    Signal,
    Slot,
    Qt,
)


class KnowledgeHubBridge(QObject):
    """Qt bridge exposing local FTS5 KnowledgeHub + UnifiedLocalSearch to QML (`backend.knowledgeHub`)."""

    changed = Signal()
    inspectDocumentRequested = Signal(str)
    folderAdded = Signal(str)
    _opDone = Signal(dict)

    def __init__(
        self,
        runtime_dir: Path,
        *,
        memory_dir: Path | None = None,
        open_conversation_fn: Callable[[str], None] | None = None,
        open_file_fn: Callable[[str], None] | None = None,
        navigate_logs_fn: Callable[[str], None] | None = None,
        inspect_document_fn: Callable[[str], None] | None = None,
        resource_gate_fn: Callable[[], tuple[bool, str]] | None = None,
        enable_watcher: bool = True,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._runtime_dir = Path(runtime_dir)
        self._memory_dir = Path(memory_dir) if memory_dir is not None else (self._runtime_dir / "personal")
        self._open_conversation_fn = open_conversation_fn
        self._open_file_fn = open_file_fn
        self._navigate_logs_fn = navigate_logs_fn
        self._inspect_document_fn = inspect_document_fn
        self._resource_gate_fn = resource_gate_fn
        self._hub = None
        self._busy = False
        self._status = ""
        self._indexing_paused_reason = ""
        self._allow_external_cloud_share = False
        self._prefs_path = self._runtime_dir / "knowledge_hub_prefs.json"
        self._artifact_path_map: dict[str, str] = {}
        self._stats: dict[str, Any] = {
            "rootCount": 0, "documentCount": 0, "linkCount": 0,
            "duplicateGroupCount": 0, "duplicateFileCount": 0,
            "excludedCount": 0, "indexSizeBytes": 0, "indexSizeMb": 0.0,
            "lastScannedAt": "", "indexingPaused": False, "indexingPausedReason": "",
            "roots": [],
        }
        self._search_results: list[dict[str, Any]] = []
        self._closed = False
        self._watcher: QFileSystemWatcher | None = None
        self._debounce_timer: QTimer | None = None
        self._periodic_timer: QTimer | None = None
        self._opDone.connect(self._on_op_done, Qt.ConnectionType.QueuedConnection)
        self._load_prefs()
        self._refresh_stats_sync()
        if enable_watcher and QCoreApplication.instance() is not None:
            self._init_watchers()

    def _load_prefs(self) -> None:
        try:
            if self._prefs_path.is_file() and not self._prefs_path.is_symlink():
                data = json.loads(self._prefs_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    self._allow_external_cloud_share = bool(data.get("allow_external_cloud_share", False))
        except Exception:
            self._allow_external_cloud_share = False

    def _save_prefs(self) -> None:
        try:
            self._runtime_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            payload = {"allow_external_cloud_share": bool(self._allow_external_cloud_share)}
            tmp = self._prefs_path.with_suffix(".json.tmp")
            fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False)
            os.replace(tmp, self._prefs_path)
            os.chmod(self._prefs_path, 0o600)
        except OSError:
            pass

    def _init_watchers(self) -> None:
        try:
            self._watcher = QFileSystemWatcher(self)
            self._watcher.directoryChanged.connect(self._on_watched_dir_changed)
            self._debounce_timer = QTimer(self)
            self._debounce_timer.setSingleShot(True)
            self._debounce_timer.setInterval(1500)
            self._debounce_timer.timeout.connect(self._run_auto_sync)

            self._periodic_timer = QTimer(self)
            self._periodic_timer.setSingleShot(False)
            self._periodic_timer.setInterval(120_000)
            self._periodic_timer.timeout.connect(self._run_auto_sync)
            self._periodic_timer.start()
            self._sync_watched_directories()
        except Exception:
            self._watcher = None

    def _sync_watched_directories(self) -> None:
        if self._watcher is None or self._closed:
            return
        try:
            current = set(self._watcher.directories())
            desired: set[str] = set()
            if self._hub is not None:
                with self._hub._lock:
                    rows = self._hub._conn.execute("SELECT root_path FROM indexed_roots").fetchall()
                for r in rows:
                    rp = str(r["root_path"])
                    p = Path(rp)
                    if p.is_dir() and not p.is_symlink():
                        desired.add(rp)
            to_remove = list(current - desired)
            if to_remove:
                self._watcher.removePaths(to_remove)
            to_add = list(desired - current)
            if to_add:
                self._watcher.addPaths(to_add)
        except Exception:
            pass

    def _on_watched_dir_changed(self, _path: str) -> None:
        if self._closed or self._debounce_timer is None:
            return
        self._debounce_timer.start()

    def _run_auto_sync(self) -> None:
        if self._closed or self._busy:
            return
        if int(self._stats.get("rootCount", 0) or 0) <= 0:
            return
        self.syncAllAuto()

    def _ensure_hub(self):
        if self._hub is None:
            from .knowledge_hub import KnowledgeHub
            self._hub = KnowledgeHub(
                self._runtime_dir / "knowledge_hub.sqlite3",
                resource_gate_fn=self._resource_gate_fn,
            )
            self._sync_watched_directories()
        return self._hub

    def _refresh_stats_sync(self) -> None:
        try:
            db_path = self._runtime_dir / "knowledge_hub.sqlite3"
            if not db_path.is_file() and self._hub is None:
                from .knowledge_hub import check_indexing_resource_gate
                gate_fn = self._resource_gate_fn or check_indexing_resource_gate
                paused, reason = gate_fn()
                self._indexing_paused_reason = str(reason or "") if paused else ""
                self._stats["indexingPaused"] = bool(paused)
                self._stats["indexingPausedReason"] = self._indexing_paused_reason
                return
            st = dict(self._ensure_hub().stats())
            self._stats = st
            self._indexing_paused_reason = str(st.get("indexingPausedReason") or "")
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

    @Property(str, notify=changed)
    def indexingPausedReason(self) -> str:
        return str(self._indexing_paused_reason or "")

    @Property(bool, notify=changed)
    def indexingPaused(self) -> bool:
        return bool(self._indexing_paused_reason)

    @Property(bool, notify=changed)
    def allowExternalCloudShare(self) -> bool:
        return bool(self._allow_external_cloud_share)

    @Slot(bool)
    def setAllowExternalCloudShare(self, allowed: bool) -> None:
        new_val = bool(allowed)
        if new_val == self._allow_external_cloud_share:
            return
        self._allow_external_cloud_share = new_val
        self._save_prefs()
        self._status = (
            "Harici modele belge pasajı paylaşımı açıldı (kişisel veriler/sırlar maskelenir, şüpheli belgeler dışlanır)."
            if new_val
            else "Harici modele belge pasajı paylaşımı kapatıldı (yalnızca yerel)."
        )
        self.changed.emit()

    def _sanitize_results_for_ui(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        from .knowledge_hub import mask_home_path

        self._artifact_path_map.clear()
        sanitized: list[dict[str, Any]] = []
        for raw_item in items:
            item = dict(raw_item)
            target = dict(item.get("target") or {}) if isinstance(item.get("target"), dict) else {}
            if item.get("kind") == "document" or target.get("type") == "document":
                raw_fp = str(target.get("file_path") or "")
                masked = str(item.get("display_path") or mask_home_path(raw_fp))
                item["display_path"] = masked
                doc_id = target.get("doc_id")
                if doc_id is None and raw_fp:
                    art_key = str(item.get("id") or f"artifact:{len(self._artifact_path_map)}")
                    self._artifact_path_map[art_key] = raw_fp
                    target["artifact_key"] = art_key
                target["display_path"] = masked
                # Never expose raw /home/<user> path in UI models; open via doc_id or verified internal map.
                target["file_path"] = masked
                item["target"] = target
            sanitized.append(item)
        return sanitized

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
                from .plain_turkish import humanize_error
                plain = isinstance(exc, ValueError) and not isinstance(exc, UnicodeError)  # the hub's own refusals are written for the reader
                res = {"status": str(exc) if plain else f"İşlem tamamlanamadı. {humanize_error(exc, fallback='')}".strip()}
            if not self._closed:
                self._opDone.emit(res)

        threading.Thread(target=_worker, name=name, daemon=True).start()

    def _on_op_done(self, payload: dict[str, Any]) -> None:
        self._busy = False
        if "stats" in payload and isinstance(payload["stats"], dict):
            self._stats = dict(payload["stats"])
            self._indexing_paused_reason = str(self._stats.get("indexingPausedReason") or "")
        if "pausedReason" in payload:
            self._indexing_paused_reason = str(payload.get("pausedReason") or "")
        if "results" in payload and isinstance(payload["results"], list):
            self._search_results = list(payload["results"])
        if "status" in payload:
            self._status = str(payload.get("status") or "")
        if payload.get("addedFolder"):
            self.folderAdded.emit(str(payload["addedFolder"]))
        self._sync_watched_directories()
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
                "addedFolder": raw,
                "status": f"Klasör indekslendi: {added} güncel/yeni, {skipped} değişmemiş, {excl} gizli/korumalı dosya hariç tutuldu.",
            }

        self._run_bg(_job, name="yaver-kh-add")

    @Slot(str)
    def addFolderUrl(self, url: str) -> None:
        from PySide6.QtCore import QUrl
        self.addFolder(QUrl(str(url or "")).toLocalFile())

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

    @Slot(int)
    def removeDocument(self, doc_id: int) -> None:
        try:
            did = int(doc_id)
        except (TypeError, ValueError):
            return

        def _job() -> dict[str, Any]:
            hub = self._ensure_hub()
            ok = hub.remove_document(did, suppress_future_index=True)
            st = hub.stats()
            remaining = [
                r for r in self._search_results
                if not (
                    isinstance(r, dict)
                    and (
                        r.get("doc_id") == did
                        or (isinstance(r.get("target"), dict) and r["target"].get("doc_id") == did)
                    )
                )
            ]
            return {
                "stats": st,
                "results": remaining,
                "status": (
                    "Belge indeksten kaldırıldı ve gelecek taramalardan hariç tutuldu (diskteki dosya korundu)."
                    if ok
                    else "Belge indekste bulunamadı."
                ),
            }

        self._run_bg(_job, name="yaver-kh-remove-doc")

    @Slot()
    def syncAll(self) -> None:
        self._sync_all_impl(respect_resource_gate=True)

    @Slot()
    def syncAllAuto(self) -> None:
        self._sync_all_impl(respect_resource_gate=True, silent_if_paused=True)

    def _sync_all_impl(self, *, respect_resource_gate: bool, silent_if_paused: bool = False) -> None:
        def _job() -> dict[str, Any]:
            hub = self._ensure_hub()
            reports = hub.sync_all(respect_resource_gate=respect_resource_gate)
            st = hub.stats()
            paused_rep = next((r for r in (reports or []) if getattr(r, "paused", False)), None)
            if paused_rep is not None:
                reason = str(getattr(paused_rep, "paused_reason", "") or st.get("indexingPausedReason") or "")
                return {
                    "stats": st,
                    "pausedReason": reason,
                    "status": reason if not silent_if_paused else self._status,
                }
            if isinstance(reports, dict):
                indexed = int(reports.get("indexed", 0) or 0)
                removed = int(reports.get("removed", 0) or 0)
            else:
                indexed = sum(int(getattr(r, "added", 0) or 0) + int(getattr(r, "updated", 0) or 0) for r in (reports or []))
                removed = sum(int(getattr(r, "removed", 0) or 0) for r in (reports or []))
            return {
                "stats": st,
                "pausedReason": str(st.get("indexingPausedReason") or ""),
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
            ui_items = self._sanitize_results_for_ui(items)
            return {
                "results": ui_items,
                "status": f"{len(ui_items)} sonuç bulundu." if ui_items else "Eşleşen yerel kayıt bulunamadı.",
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
            hub = self._ensure_hub()
            doc_id = target.get("doc_id")
            if doc_id is None:
                doc_id = result.get("doc_id")
            raw_fp = ""
            art_key = str(target.get("artifact_key") or "")
            if art_key and art_key in self._artifact_path_map:
                raw_fp = self._artifact_path_map[art_key]
            else:
                raw_fp = str(target.get("file_path") or "")

            safe_path = hub.resolve_safe_document_path(
                doc_id=int(doc_id) if doc_id is not None else None,
                file_path=raw_fp,
            )
            if safe_path is None:
                self._status = (
                    "Güvenlik doğrulaması başarısız: Belge artık indekslenen klasörler altında değil, "
                    "silinmiş veya hariç tutulan bir dosya."
                )
                self.changed.emit()
                return
            if callable(self._open_file_fn):
                self._open_file_fn(str(safe_path))
        elif t_type == "task":
            cid = str(target.get("conversation_id") or "")
            if cid and callable(self._open_conversation_fn):
                self._open_conversation_fn(cid)
            elif callable(self._navigate_logs_fn):
                self._navigate_logs_fn(str(target.get("task_id") or target.get("checkpoint_id") or ""))

    @Slot("QVariantMap")
    def inspectWithYaver(self, result: dict[str, Any]) -> None:
        if not isinstance(result, dict):
            return
        from .knowledge_hub import mask_home_path
        from .sensitive_text import mask_secrets

        title = mask_secrets(str(result.get("title") or "Belge")).strip()
        loc = str(result.get("location_label") or result.get("section_title") or "").strip()
        display_path = mask_home_path(str(result.get("display_path") or "")).strip()
        loc_part = f" ({loc})" if loc else ""
        path_part = f" [Kaynak: {display_path}]" if display_path else ""
        prompt = f"Yerel Bilgi Merkezindeki '{title}'{loc_part}{path_part} belgesini incele ve özetle."
        self.inspectDocumentRequested.emit(prompt)
        if callable(self._inspect_document_fn):
            self._inspect_document_fn(prompt)

    def close(self) -> None:
        self._closed = True
        for timer in (self._debounce_timer, self._periodic_timer):
            if timer is not None:
                try:
                    timer.stop()
                except Exception:
                    pass
        if self._watcher is not None:
            try:
                dirs = self._watcher.directories()
                if dirs:
                    self._watcher.removePaths(dirs)
            except Exception:
                pass
            self._watcher = None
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
        on_wipe: Callable[[bool], None] | None = None,
        at_work: Callable[[], bool] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._runtime_dir = Path(runtime_dir)
        self._on_wipe, self._at_work = on_wipe, at_work or (lambda: False)
        self._wipe_plan: dict[str, Any] = {}
        self._wipe_note: str | None = None  # None: the result of the last time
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
        return RollbackManager(self._runtime_dir)  # the same folder the tools write to and the summary counts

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

    # ---- "Her şeyi sil": this only counts and asks; wipe.py deletes after the window is closed
    @Property("QVariantMap", notify=changed)
    def wipePlan(self) -> dict[str, Any]:
        return dict(self._wipe_plan)

    @Property(str, notify=changed)
    def wipeStatus(self) -> str:
        from .wipe import last_result, result_text
        return self._wipe_note if self._wipe_note is not None else result_text(last_result(self._runtime_dir))

    @Property(bool, notify=changed)
    def wipeOk(self) -> bool:
        from .wipe import last_result
        return self._wipe_note is None and bool(last_result(self._runtime_dir).get("ok"))

    @Slot()
    def loadWipePlan(self) -> None:
        from .wipe import plan
        try:
            found = plan(self._runtime_dir, self._memory_dir)
            self._wipe_plan, self._wipe_note = {**found, "nothing": not found["groups"]}, None
        except Exception as exc:
            self._wipe_plan, self._wipe_note = {}, f"Kayıtlar sayılamadı ({type(exc).__name__}); hiçbir şey silinmedi."
        self.changed.emit()

    @Slot(bool)
    def confirmWipe(self, files_too: bool) -> None:
        if not self._wipe_plan.get("groups") or not callable(self._on_wipe):
            return  # only what was shown can be confirmed
        if self._at_work():
            self._wipe_note = "Yaver bir görev yaparken silme başlamaz. Görev bitince ya da durdurunca yeniden dene."
            self.changed.emit()
            return
        self._on_wipe(bool(files_too))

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
            self._status = str(res.get("message_tr") or res.get("error_tr") or ("İşlem geri alındı." if res.get("ok") else "İşlem geri alınamadı."))
        except Exception as exc:
            self._status = f"Geri alma tamamlanamadı ({type(exc).__name__})."
        self.refreshPrivacyRollback()


class StandingBansBridge(QObject):
    """The owner's lasting bans for the settings page (`backend.standingBans`): shown, and taken back one at a time by the owner's own press."""

    changed = Signal()

    def __init__(self, engine: Callable[[], Any], *, chats: Callable[[], list[dict[str, Any]]] | None = None,
                 at_work: Callable[[], bool] | None = None, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._engine, self._chats, self._at_work = engine, chats or (lambda: []), at_work or (lambda: False)
        self._bans: list[dict[str, Any]] = []
        self._status, self._failed = "", False

    @Property("QVariantList", notify=changed)
    def bans(self) -> list[dict[str, Any]]:
        return list(self._bans)

    @Property(str, notify=changed)
    def status(self) -> str:
        return self._status

    @Property(bool, notify=changed)
    def failed(self) -> bool:
        return self._failed

    def _read(self) -> None:
        import time

        titles = {str(c.get("id")): str(c.get("title") or "") for c in self._chats() or ()}
        rows = []
        for ban in self._engine().owner.standing():
            where = "Her sohbette ve otomasyonda geçerli" if ban.always else "Söylendiği sohbette geçerli; başka yerde önce sorulur"
            title = titles.get(ban.conversation_id, "")
            rows.append({"id": ban.id, "text": ban.text, "always": ban.always, "detail": " · ".join(
                [where, time.strftime("%d.%m.%Y %H:%M", time.localtime(ban.said_at)), *([f"“{title[:60]}”"] if title else [])])})
        self._bans = rows

    def _show(self, status: str, failed: bool) -> None:
        self._status, self._failed = status, failed
        self.changed.emit()

    @Slot()
    def refresh(self) -> None:
        try:
            self._read()
            self._show("", False)
        except Exception:
            self._bans = []
            self._show("Yasakların şu anda okunamıyor; hepsi yürürlükte sayılır ve Yaver önce sorar.", True)

    @Slot(int, str)
    def takeBack(self, ban_id: int, text: str) -> None:
        if self._at_work():
            self._show("Yaver bir görev yaparken yasak kaldırılamaz. Görev bitince ya da durdurunca yeniden dene.", True)
            return
        try:
            done = self._engine().take_back_ban(int(ban_id), str(text))
            self._read()
        except Exception:
            done = False
        self._show("Yasak kaldırıldı." if done else "Yasak kaldırılamadı ve yürürlükte kaldı. Listeyi yenileyip yeniden dene.", not done)

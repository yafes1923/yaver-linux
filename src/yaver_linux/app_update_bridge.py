"""Qt/QML bridge for Yaver Linux application updates (separate from system & component updates)."""
from __future__ import annotations

from pathlib import Path
import threading
from typing import Any, Callable

from PySide6.QtCore import Property, QCoreApplication, QObject, QTimer, Qt, Signal, Slot

from .app_updates import (
    format_notes_tr,
    note_points,
    is_newer_stable,
    size_text,
    AppReleaseInfo,
    AppUpdateManager,
    AppUpdateResult,
    DEFAULT_UPDATE_CHECK_INTERVAL_SECONDS,
    spawn_application_restart,
)


MANDATORY_RETRY_MS = 60_000


class AppUpdateBridge(QObject):
    """QML arayüzüne bağlı asenkron uygulama güncelleme köprüsü."""

    changed = Signal()
    _checkFinished = Signal(object)
    _progressQueued = Signal(float, str)
    _installFinished = Signal(object)
    _rollbackFinished = Signal(object)

    def __init__(
        self,
        manager: AppUpdateManager,
        *,
        active_task_check: Callable[[], bool] | None = None,
        preferences_getter: Callable[[], dict[str, Any]] | None = None,
        profile_path: Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self.manager = manager
        self._active_task_check = active_task_check or (lambda: False)
        self._preferences_getter = preferences_getter or (lambda: {})
        self._profile_path = profile_path
        self._info: AppReleaseInfo = manager.last_release_info
        self._checking = False
        self._installing = False
        self._progress = 0.0
        self._stage_message = ""
        self._status_message = ""
        self._error_message = str(self._info.error or "")
        self._mandatory_seen = self._info.available_version if manager.is_mandatory_restriction_active else ""
        self._restart_required = False
        self._cancel_event: threading.Event | None = None
        self._startup_timer = QTimer(self)
        self._startup_timer.setSingleShot(True)
        self._startup_timer.timeout.connect(self.checkNow)
        self._periodic_timer = QTimer(self)
        self._periodic_timer.setInterval(DEFAULT_UPDATE_CHECK_INTERVAL_SECONDS * 1000)
        self._periodic_timer.timeout.connect(self.checkNow)

        self._checkFinished.connect(self._on_check_finished, Qt.ConnectionType.QueuedConnection)
        self._progressQueued.connect(self._on_progress, Qt.ConnectionType.QueuedConnection)
        self._installFinished.connect(self._on_install_finished, Qt.ConnectionType.QueuedConnection)
        self._rollbackFinished.connect(self._on_rollback_finished, Qt.ConnectionType.QueuedConnection)

    def schedule_startup_check(self, delay_ms: int = 4500) -> None:
        self._startup_timer.start(max(200, int(delay_ms)))
        if not self._periodic_timer.isActive():
            self._periodic_timer.start()

    @Property(str, notify=changed)
    def currentVersion(self) -> str:
        return self.manager.current_version

    @Property(str, notify=changed)
    def availableVersion(self) -> str:
        return self._info.available_version

    @Property(bool, notify=changed)
    def updateAvailable(self) -> bool:
        return bool(self._info.update_available and self._info.signature_verified)

    @Property(bool, notify=changed)
    def bannerVisible(self) -> bool:
        if self._restart_required:
            return True
        if not self.updateAvailable:
            return False
        if self.mandatoryActive:
            return True
        return not self.manager.is_deferred(self._info.available_version)

    @Property(str, notify=changed)
    def updateLevel(self) -> str:
        return self._info.level

    @Property(str, notify=changed)
    def updateLevelLabel(self) -> str:
        return self._info.level_label_tr

    @Property(str, notify=changed)
    def releaseNotes(self) -> str:
        return format_notes_tr(self._info.notes_tr)

    @Property("QStringList", notify=changed)
    def summaryPoints(self) -> list[str]:
        return note_points(self._info.notes_tr)

    @Property(str, notify=changed)
    def updateSizeText(self) -> str:
        return size_text(int(self._info.archive_size or 0))

    @Property(str, notify=changed)
    def releaseUrl(self) -> str:
        return self._info.release_url

    @Property(str, notify=changed)
    def publishedAt(self) -> str:
        return self._info.published_at

    @Property(bool, notify=changed)
    def signatureVerified(self) -> bool:
        return bool(self._info.signature_verified)

    @Property(bool, notify=changed)
    def mandatoryActive(self) -> bool:
        return bool(self.manager.is_mandatory_restriction_active)

    @Property(bool, notify=changed)
    def offline(self) -> bool:
        return bool(self._info.offline)

    @Property(bool, notify=changed)
    def checking(self) -> bool:
        return self._checking

    @Property(bool, notify=changed)
    def installing(self) -> bool:
        return self._installing

    @Property(float, notify=changed)
    def progress(self) -> float:
        return self._progress

    @Property(str, notify=changed)
    def stageMessage(self) -> str:
        return self._stage_message

    @Property(str, notify=changed)
    def statusMessage(self) -> str:
        return self._status_message

    @Property(str, notify=changed)
    def errorMessage(self) -> str:
        return self._error_message

    @Property(bool, notify=changed)
    def restartRequired(self) -> bool:
        return self._restart_required

    @Property(bool, notify=changed)
    def canRollback(self) -> bool:
        return self.manager.has_rollback_backup()

    @Property(bool, notify=changed)
    def selfUpdateSupported(self) -> bool:
        return bool(self.manager.self_update_support()[0])

    @Property(str, notify=changed)
    def installGuidance(self) -> str:
        return str(self.manager.self_update_support()[1])

    @Property(str, notify=changed)
    def lastBackupVersion(self) -> str:
        return self.manager.last_backup_version()

    @Property("QVariantList", notify=changed)
    def history(self) -> list[dict[str, Any]]:
        return list(self.manager.state.get("history") or [])

    @Property(str, notify=changed)
    def historyText(self) -> str:
        names = {"update": "Güncellendi", "update_failed": "Güncelleme başarısız", "rollback": "Önceki sürüme dönüldü",
                 "rollback_failed": "Geri dönüş başarısız", "interrupted_restored": "Yarım kalan güncelleme geri alındı", "manual_repair": "Elle kurulan sürüm korundu"}
        lines = []
        for row in list(self.manager.state.get("history") or [])[:10]:
            versions = " → ".join(str(v) for v in (row.get("from_version"), row.get("to_version")) if v)
            text = f"{str(row.get('timestamp') or '')[:10]} · {names.get(row.get('action'), 'Kayıt')} · {versions}"
            lines.append(text + (f"\n   {row['error']}" if row.get("error") else ""))
        return "\n".join(lines)

    @Slot()
    def checkNow(self) -> None:
        if self._checking or self._installing:
            return
        self._checking = True
        self._error_message = ""
        self._status_message = "Yeni kararlı Yaver Linux sürümü denetleniyor…"
        self.changed.emit()

        def _worker() -> None:
            info = self.manager.check_for_updates()
            self._checkFinished.emit(info)

        threading.Thread(target=_worker, daemon=True, name="yaver-app-update-check").start()

    def _on_check_finished(self, info: AppReleaseInfo) -> None:
        self._checking = False
        self._info = info
        if info.level == "mandatory" and info.mandatory_verified:
            self._mandatory_seen = info.available_version
        self._error_message = str(info.error or "")
        if info.update_available and info.signature_verified:
            self._status_message = (
                f"Yeni kararlı sürüm hazır: v{info.available_version} ({info.level_label_tr} · Ed25519 imzası doğrulandı)."
            )
            if self._notifications_enabled():
                self.manager.notify_available_update(info)
        elif info.offline:
            if self._mandatory_seen and is_newer_stable(self._mandatory_seen, self.manager.current_version):
                QTimer.singleShot(MANDATORY_RETRY_MS, self, self.checkNow)  # kısa bir kesinti zorunlu sürümü saatlerce ertelemesin
            self._status_message = "İnternet veya GitHub erişimi yok; uygulama çevrimdışı olarak sorunsuz çalışmaya devam eder."
        elif info.error:
            self._status_message = info.error
        else:
            self._status_message = f"Yaver Linux güncel (v{self.manager.current_version})."
        self.changed.emit()

    @Slot()
    def dismissForNow(self) -> None:
        if self.mandatoryActive:
            return
        if self._info.available_version:
            self.manager.dismiss_version(self._info.available_version)
        self.changed.emit()

    @Slot()
    def skipVersion(self) -> None:
        if self.mandatoryActive or not self._info.available_version:
            return
        self.manager.skip_version(self._info.available_version)
        self._status_message = f"{self._info.available_version} sürümü bir daha sorulmayacak. İstersen buradan kurabilirsin."
        self.changed.emit()

    @Slot()
    def quitApp(self) -> None:
        app = QCoreApplication.instance()
        if app is not None and not self._installing:
            app.quit()

    @Slot()
    def startUpdate(self) -> None:
        if self._installing or self._checking:
            return
        if self._active_task_check():
            self._error_message = "Aktif görev çalışırken güncelleme başlatılmaz. Görev bitince yeniden deneyin."
            self._status_message = self._error_message
            self.changed.emit()
            return
        if not self.updateAvailable:
            self._error_message = "Kurulabilecek imzası doğrulanmış yeni sürüm yok."
            self.changed.emit()
            return
        supported, guidance = self.manager.self_update_support()
        if not supported:
            # Wheel/paket kurulumu: site-packages üzerine yazılmaz, Türkçe yol gösterilir.
            self._error_message = guidance
            self._status_message = guidance
            self.changed.emit()
            return
        self._installing = True
        self._progress = 0.02
        self._error_message = ""
        self._stage_message = "Güncelleme başlatılıyor…"
        self._status_message = self._stage_message
        self._cancel_event = threading.Event()
        self.changed.emit()

        info_copy = self._info
        cancel_ev = self._cancel_event

        def _worker() -> None:
            res = self.manager.install_update(
                info_copy,
                progress_cb=lambda p, m: self._progressQueued.emit(p, m),
                cancel_event=cancel_ev,
                active_task_check=self._active_task_check,
            )
            self._installFinished.emit(res)

        threading.Thread(target=_worker, daemon=True, name="yaver-app-update-install").start()

    @Slot()
    def cancelUpdate(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()
            self._stage_message = "Güncelleme iptal ediliyor…"
            self.changed.emit()

    def _on_progress(self, pct: float, msg: str) -> None:
        self._progress = pct
        self._stage_message = msg
        self._status_message = msg
        self.changed.emit()

    def _on_install_finished(self, res: AppUpdateResult) -> None:
        self._installing = False
        self._cancel_event = None
        self._info = self.manager.last_release_info
        if res.ok:
            self._progress = 1.0
            self._restart_required = True
            self._error_message = ""
            self._stage_message = f"v{res.new_version} kuruldu — yeniden başlatma hazır."
            self._status_message = res.message_tr
        else:
            self._progress = 0.0
            self._error_message = res.error or res.message_tr
            self._stage_message = "Güncelleme tamamlanamadı."
            self._status_message = res.message_tr or res.error
        self.changed.emit()

    @Slot()
    def rollback(self) -> None:
        if self._installing or self._checking:
            return
        if self._active_task_check():
            self._error_message = "Aktif görev çalışırken geri alma başlatılmaz."
            self.changed.emit()
            return
        self._installing = True
        self._stage_message = "Önceki sürüme güvenli geri dönüş yapılıyor…"
        self.changed.emit()

        def _worker() -> None:
            res = self.manager.rollback_last_update()
            self._rollbackFinished.emit(res)

        threading.Thread(target=_worker, daemon=True, name="yaver-app-update-rollback").start()

    def _on_rollback_finished(self, res: AppUpdateResult) -> None:
        self._installing = False
        self._info = self.manager.last_release_info
        if res.ok:
            self._restart_required = True
            self._error_message = ""
            self._status_message = res.message_tr
            self._stage_message = f"v{res.new_version} geri yüklendi."
        else:
            self._error_message = res.error
            self._status_message = res.error
        self.changed.emit()

    @Slot()
    def restartNow(self) -> None:
        """Bilgisayarı değil, yalnızca Yaver Linux uygulamasını temiz yeniden başlatır."""
        if self._installing:
            return
        spawn_application_restart(self.manager.app_root, profile=self._profile_path)
        app = QCoreApplication.instance()
        if app is not None:
            QTimer.singleShot(120, app.quit)

    def _notifications_enabled(self) -> bool:
        try:
            prefs = self._preferences_getter()
            if isinstance(prefs, dict):
                return bool(prefs.get("desktopNotifications", True))
        except Exception:
            pass
        return True

    def close(self) -> None:
        self._startup_timer.stop()
        self._periodic_timer.stop()
        if self._cancel_event is not None:
            self._cancel_event.set()

"""Qt/QML bridge for Phase 5 Automation, Background Scheduler, and Yaver Guardian.

Exposes `backend.automation` to `AutomationPage.qml` ("Otomasyon ve Görevler"), runs due
tasks and opt-in Guardian scans off the GUI thread, connects `QtDBus` `PrepareForSleep`
events, and enforces zero idle AI consumption.
"""
from __future__ import annotations
from .paths import project_root as _yaver_root

import json
import os
import threading
import time
from typing import Any, Callable

from PySide6.QtCore import Property, QObject, QTimer, Qt, Signal, Slot

from .agent.automation import current_results, LOGIN_SCHEDULES, AutomationService, send_kde_notification
from .agent.guardian import GuardianService, finite_number
from .agent.automation_summary import group_runs, presentation
from .plain_turkish import humanize_error


RUNS_PER_PAGE = 30


class AutomationBridge(QObject):
    changed = Signal()
    guardianChanged = Signal()
    scanProgressChanged = Signal()
    securityUpdateProgressChanged = Signal()
    notificationEmitted = Signal(str, str, str)
    investigationRequested = Signal(str)
    investigationContextRequested = Signal(str, dict)
    schedulerTick = Signal()
    _refreshRequested = Signal()
    _scanProgressUpdated = Signal(dict)
    _securityUpdateProgressUpdated = Signal(dict)
    _speakRequested = Signal(str, str)
    _issueInvestigationReady = Signal(dict)

    def __init__(
        self,
        automation: AutomationService,
        guardian: GuardianService,
        *,
        mode_getter: Callable[[], str],
        quota_checker: Callable[[], tuple[bool, str, float]] | None = None,
        speak_fn: Callable[[str], None] | None = None,
        dnd_getter: Callable[[], bool] | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._automation = automation
        self._guardian = guardian
        self._speak_fn = speak_fn
        self._busy = False
        self._status_message = ""
        self._automation_status_message = ""
        self._closed = False
        self._bg_threads: list[threading.Thread] = []
        self._scheduler_thread = None
        self._maintenance_active = lambda: False
        self._tasks: list[dict[str, Any]] = []
        self._runs: list[dict[str, Any]] = []
        self._run_page = 0
        self._run_total = 0
        self._timer_status: dict[str, Any] = {}
        self._guardian_state: dict[str, Any] = {}
        self._last_investigation_context: dict[str, Any] = {}

        # Bind runtime callbacks onto services
        self._automation._mode_getter = mode_getter
        self._automation._quota_checker = quota_checker
        self._automation._on_notify = self._handle_automation_notify
        self._automation._on_changed = self._schedule_refresh
        self._guardian._on_alert = self._handle_guardian_alert
        self._guardian._on_changed = self._schedule_refresh
        self._guardian._on_scan_progress = self._emit_scan_progress
        self._guardian._on_security_update_progress = self._emit_security_update_progress
        self._scan_progress_cache: dict[str, Any] = {"running": False, "scanned": 0, "total": 0, "current": ""}
        self._security_update_progress_cache: dict[str, Any] = {
            "running": False, "completed": 0, "total": 6, "stage_tr": "",
            "succeeded": [], "failed": [], "skipped": [], "status": "", "summary_tr": "", "finished_at_tr": "",
        }
        self._access_technical_detail = ""
        if dnd_getter is not None:
            self._guardian._dnd_getter = dnd_getter

        # Reconcile any interrupted runs from a prior crash/reboot on startup
        self._automation.store.reconcile_interrupted_runs()

        # Lightweight 30s scheduler tick (zero AI calls when no job is due)
        self._sched_timer = QTimer(self)
        self._sched_timer.setInterval(30_000)
        self._sched_timer.timeout.connect(self._tick_due_async)
        self._sched_timer.start()

        # Adaptive Guardian timer (active ONLY when opt-in Guardian is enabled)
        self._guardian_timer = QTimer(self)
        self._guardian_timer.timeout.connect(self._tick_guardian_async)
        # Lightweight fast-sampling timer for custom sustained-duration Guardian rules (zero AI calls)
        self._guardian_quick_timer = QTimer(self)
        self._guardian_quick_timer.timeout.connect(self._tick_guardian_quick_async)

        # Lightweight 3s live-refresh timer active ONLY while Health or Security page is visible (zero AI calls)
        self._health_page_active = False
        self._security_page_active = False
        self._live_refresh_busy = False
        self._guardian_live_timer = QTimer(self)
        self._guardian_live_timer.setInterval(3000)
        self._guardian_live_timer.timeout.connect(self._tick_guardian_live_async)

        self._refresh_pending = False
        self._refreshRequested.connect(self._do_scheduled_refresh, Qt.ConnectionType.QueuedConnection)
        self._scanProgressUpdated.connect(self._apply_scan_progress, Qt.ConnectionType.QueuedConnection)
        self._securityUpdateProgressUpdated.connect(self._apply_security_update_progress, Qt.ConnectionType.QueuedConnection)
        self._issueInvestigationReady.connect(self._finish_issue_investigation, Qt.ConnectionType.QueuedConnection)
        self._speakRequested.connect(self._do_speak_on_gui_thread, Qt.ConnectionType.QueuedConnection)
        self._dbus_connected = False
        self._connect_login1_sleep_signal()
        self.refresh()
        self._sync_guardian_timer()
        self._startup_due_timer = QTimer(self)
        self._startup_due_timer.setSingleShot(True)
        self._startup_due_timer.timeout.connect(self._tick_due_async)
        self._startup_guardian_timer = QTimer(self)
        self._startup_guardian_timer.setSingleShot(True)
        self._startup_guardian_timer.timeout.connect(lambda: self._tick_guardian_async(startup=True))
        if any(task.get("enabled") for task in self._tasks):
            self._startup_due_timer.start(0)
        # Populate initial Guardian cards asynchronously when enabled and no card snapshot exists yet
        cached = self._guardian_state.get("last_scan") or {}
        if self._guardian_state.get("enabled") and (not cached.get("health_cards") or cached.get("card_schema") != 3):
            self._startup_guardian_timer.start(1500)

    def _connect_login1_sleep_signal(self) -> None:
        try:
            from PySide6.QtDBus import QDBusConnection
            bus = QDBusConnection.systemBus()
            if bus.isConnected():
                self._dbus_connected = bus.connect(
                    "org.freedesktop.login1",
                    "/org/freedesktop/login1",
                    "org.freedesktop.login1.Manager",
                    "PrepareForSleep",
                    self._on_prepare_for_sleep,
                )
        except Exception:
            self._dbus_connected = False

    @Slot(bool)
    def _on_prepare_for_sleep(self, sleeping: bool) -> None:
        self._automation.set_sleep_state(bool(sleeping))

    @Slot(str, str)
    def _do_speak_on_gui_thread(self, text: str, kind: str = "automation") -> None:
        if callable(self._speak_fn) and str(text or "").strip():
            try:
                try:
                    self._speak_fn(str(text).strip()[:280], kind)
                except TypeError:
                    self._speak_fn(str(text).strip()[:280])
            except Exception:
                pass

    def _handle_automation_notify(
        self,
        title: str,
        body: str,
        urgency: str,
        spoken: bool,
        desktop: bool = True,
    ) -> bool:
        is_failed = (urgency == "critical")
        delivered = False
        if desktop:
            delivered = bool(send_kde_notification(
                title,
                body,
                urgency=urgency,
                category="yaver.automation",
                route_page="logs" if is_failed else "automation",
                failed=is_failed,
            ))
        self.notificationEmitted.emit(title, body, urgency)
        if spoken and callable(self._speak_fn):
            spoken_msg = body if (body and title.lower() in body.lower()) else f"{title}. {body}"
            from .audio.speech_policy import whole_sentences
            self._speakRequested.emit(whole_sentences(spoken_msg), "automation")
            delivered = True
        return delivered

    def _handle_guardian_alert(self, finding: dict[str, Any], is_critical: bool) -> None:
        from .agent.guardian import format_alert_tr, guardian_notification_key, rule_domain
        title, body = format_alert_tr(finding)
        domain = rule_domain(str(finding.get("rule_id") or ""))
        cat = "jarvis.security" if domain == "security" else "jarvis.guardian"
        urg = "critical" if is_critical else ("low" if finding.get("alert_kind") == "resolved" else "normal")
        if finding.get("notify_desktop", True):
            rkey = str(finding.get("replace_key") or guardian_notification_key(finding))
            send_kde_notification(
                title,
                body,
                urgency=urg,
                category=cat,
                route_page="security" if domain == "security" else "health",
                detail_id=str(finding.get("_issue_key") or finding.get("key") or finding.get("issue_key")
                              or finding.get("rule_id") or ""),
                replace_key=rkey,
            )
        self.notificationEmitted.emit(title, body, urg)
        if finding.get("alert_kind") != "resolved" and self._status_message and \
                self._status_message == getattr(self, "_scan_summary_shown", None):
            # The last scan's "Aktif bulgu: N" no longer holds once a realtime alert arrives; the cards are live.
            self._status_message = ""
        if finding.get("notify_spoken") and finding.get("alert_kind") != "resolved" and callable(self._speak_fn):
            sp_title = " ".join(str(finding.get("title_tr") or "").split())[:95]
            sp_area = "Güvenlik uyarısı" if domain == "security" else "Sistem sağlığı uyarısı"
            self._speakRequested.emit(f"{sp_area}: {sp_title}. Ayrıntılar Yaver ekranında.", "security")

    def _schedule_refresh(self) -> None:
        if self._refresh_pending:
            return
        self._refresh_pending = True
        self._refreshRequested.emit()

    def _do_scheduled_refresh(self) -> None:
        self._refresh_pending = False
        if getattr(self, "_closed", False):
            return
        self.refresh()

    def _sync_guardian_timer(self) -> None:
        cfg = self._guardian.get_config()
        if cfg.get("enabled"):
            interval_ms = max(60_000, int(cfg.get("interval_seconds", 300)) * 1000)
            self._guardian_timer.setInterval(interval_ms)
            if not self._guardian_timer.isActive():
                self._guardian_timer.start()
            if cfg.get("realtime_enabled", True) and not self._closed:
                self._guardian.start_realtime()
            else:
                self._guardian.stop_realtime()
            rules = [r for r in (cfg.get("custom_rules") or []) if isinstance(r, dict) and r.get("enabled", True)]
            if rules:
                min_s = min(max(10, int(r.get("sample_interval_seconds") or 30)) for r in rules)
                self._guardian_quick_timer.setInterval(min_s * 1000)
                if not self._guardian_quick_timer.isActive():
                    self._guardian_quick_timer.start()
            else:
                self._guardian_quick_timer.stop()
        else:
            self._guardian_timer.stop()
            self._guardian_quick_timer.stop()
            self._guardian.stop_realtime()

    def _tick_due_async(self) -> None:
        if not self._closed:
            self.schedulerTick.emit()
        if self._closed or self._maintenance_active() or (self._scheduler_thread and self._scheduler_thread.is_alive()):
            return
        self._scheduler_thread = threading.Thread(
            target=self._automation.tick_due_tasks,
            daemon=True,
            name="jarvis-auto-tick",
        )
        self._scheduler_thread.start()

    def _start_background(self, target, name: str):
        """Daemon worker that close() can wait for; none is started once the bridge is closed."""
        if self._closed:
            return None
        self._bg_threads = [t for t in self._bg_threads if t.is_alive()]
        thread = threading.Thread(target=target, daemon=True, name=name)
        self._bg_threads.append(thread)
        thread.start()
        return thread

    def _tick_guardian_async(self, startup: bool = False) -> None:
        if not self._guardian.get_config().get("enabled"):
            return
        from .agent.guardian_daemon import is_daemon_holding_lock
        from .agent.automation import _guardian_scan_due
        daemon_active = is_daemon_holding_lock(self._guardian.runtime_dir)
        # When the background Guardian daemon is already running and its scan is fresh, avoid duplicate GUI scans!
        if daemon_active and not startup and not _guardian_scan_due(self._guardian):
            self._schedule_refresh()
            return
        # The startup pass only fills the cards: it reads the cached advisory list (no download, no CPU spike at
        # login); the periodic scan refreshes advisories from the network.
        kwargs = {"allow_network": False} if startup else {}
        def _run_periodic():
            try:
                self._guardian.run_scan(manual=False, include_vulnerabilities=True, **kwargs)
                if not startup and not daemon_active:
                    try:
                        self._guardian.run_due_scheduled_scans()
                    except Exception:
                        pass
            finally:
                self._schedule_refresh()
        self._start_background(_run_periodic, "jarvis-guardian-tick")

    def _tick_guardian_quick_async(self) -> None:
        if not self._guardian.get_config().get("enabled"):
            return
        self._start_background(lambda: self._guardian.run_quick_rule_check(), "jarvis-guardian-quick")

    def _tick_guardian_live_async(self) -> None:
        if self._closed or self._live_refresh_busy or not (self._health_page_active or self._security_page_active):
            return
        self._live_refresh_busy = True

        def _worker():
            try:
                self._guardian.refresh_live_metrics()
            finally:
                self._live_refresh_busy = False
                if not self._closed:
                    self._schedule_refresh()

        self._start_background(_worker, "jarvis-guardian-live")

    def _sync_live_timer(self) -> None:
        active = bool(self._health_page_active or self._security_page_active)
        if active and not self._closed:
            if not self._guardian_live_timer.isActive():
                self._guardian_live_timer.start()
            # Refresh immediately when the user opens the page
            self._tick_guardian_live_async()
        else:
            self._guardian_live_timer.stop()

    def close(self) -> None:
        self._closed = True
        self._startup_due_timer.stop()
        self._startup_guardian_timer.stop()
        self._sched_timer.stop()
        self._guardian_timer.stop()
        self._guardian_quick_timer.stop()
        self._guardian_live_timer.stop()
        # Let in-flight work record its result (bounded), then close Guardian so nothing re-creates the profile.
        deadline = time.monotonic() + 5.0
        for thread in list(self._bg_threads) + [t for t in (getattr(self, "_scheduler_thread", None),) if t]:
            if thread is not threading.current_thread():
                thread.join(max(0.0, deadline - time.monotonic()))
        self._guardian.close()

    # ---- Qt Properties ----

    @Property("QVariantList", notify=changed)
    def tasks(self):
        return self._tasks

    @Property("QVariantList", notify=changed)
    def runGroups(self):
        return list(getattr(self, "_run_groups", []))

    @Property("QVariantList", notify=changed)
    def runs(self):
        return self._runs

    @Property("QVariantMap", notify=changed)
    def runPage(self):
        """Which part of the whole history the list shows; older runs come from the archive."""
        first = self._run_page * RUNS_PER_PAGE
        return {"first": first + 1, "last": min(first + RUNS_PER_PAGE, self._run_total), "total": self._run_total,
                "newer": self._run_page > 0, "older": first + RUNS_PER_PAGE < self._run_total}

    @Slot(int)
    def turnRunPage(self, step: int) -> None:
        """+1: older runs, -1: newer ones."""
        pages = max(1, -(-self._run_total // RUNS_PER_PAGE))
        page = max(0, min(pages - 1, self._run_page + int(step)))
        if page != self._run_page:
            self._run_page = page
            self.refresh()

    @Property("QVariantMap", notify=changed)
    def timerStatus(self):
        return self._timer_status

    @Property(bool, notify=guardianChanged)
    def guardianEnabled(self) -> bool:
        return bool(self._guardian_state.get("enabled", True))

    @Property(bool, notify=guardianChanged)
    def guardianRealtimeEnabled(self) -> bool:
        return bool(self._guardian_state.get("realtime_enabled", True))

    @Property(bool, notify=guardianChanged)
    def guardianAntivirusRealtimeEnabled(self) -> bool:
        return bool(self._guardian_state.get("antivirus_realtime_enabled", False))

    @Property("QVariantMap", notify=guardianChanged)
    def guardianQuickScanSchedule(self):
        return dict(self._guardian_state.get("quick_scan_schedule") or {"enabled": True, "frequency": "daily", "hour": 13, "minute": 0})

    @Property("QVariantMap", notify=guardianChanged)
    def guardianFullScanSchedule(self):
        return dict(self._guardian_state.get("full_scan_schedule") or {"enabled": True, "frequency": "weekly", "weekday": 6, "hour": 21, "minute": 0})

    @Property("QVariantMap", notify=guardianChanged)
    def guardianDeferredScanStatus(self):
        return dict(self._guardian_state.get("deferred_scan_status") or {})

    @Property(bool, notify=guardianChanged)
    def guardianSpokenCritical(self) -> bool:
        return bool(self._guardian_state.get("notify_spoken_critical", False))

    @Property("QVariantMap", notify=guardianChanged)
    def guardianRealtimeStatus(self):
        return dict(self._guardian_state.get("realtime") or {})

    @Property("QVariantMap", notify=guardianChanged)
    def guardianAccessMonitor(self):
        from .agent.guardian_access_client import monitor_status
        st = monitor_status()
        st.update((self._guardian_state.get("realtime") or {}).get("access_monitor") or {})
        if getattr(self, "_access_technical_detail", ""):
            st["technical_detail"] = self._access_technical_detail
        return st

    @Property(bool, notify=guardianChanged)
    def guardianAccessBusy(self) -> bool:
        return bool(getattr(self, "_access_busy", False))

    def _run_access_installer(self, uninstall: bool) -> None:
        """Owner-initiated only (button). Builds the helper into a private staging dir and asks Polkit."""
        if getattr(self, "_access_busy", False):
            return
        self._access_busy = True
        self._status_message = ("Guardian çekirdek koruması kaldırılıyor; sistem yetkilendirme penceresinde onay bekleniyor…" if uninstall
                                else "Guardian çekirdek koruması hazırlanıyor; sistem yetkilendirme penceresinde onay bekleniyor…")
        self.guardianChanged.emit()

        def _worker():
            import hashlib, json, os, shutil, subprocess, sys, tempfile
            from pathlib import Path
            ok, msg = False, ""
            try:
                root = _yaver_root()
                stage = Path(tempfile.mkdtemp(prefix="jarvis-access-", dir=str(self._guardian.runtime_dir)))
                os.chmod(stage, 0o700)
                installer = stage / "installer.py"
                shutil.copyfile(root / "tools" / "install_guardian_access_monitor.py", installer)
                argv = ["/usr/bin/pkexec", "/usr/bin/python3", "-I", str(installer)]
                if uninstall:
                    argv.append("--uninstall")
                else:
                    sys.path.insert(0, str(root / "tools"))
                    from build_guardian_access_monitor import build
                    artifact = build(stage / "guardian-access-monitor")
                    from .agent.guardian_access_client import build_access_config
                    cfg = build_access_config(os.getuid(), Path.home())
                    (stage / "config.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
                    argv += ["--artifact", str(artifact), "--sha256", hashlib.sha256(artifact.read_bytes()).hexdigest(),
                             "--config", str(stage / "config.json")]
                r = subprocess.run(argv, capture_output=True, text=True, timeout=600, check=False)
                ok = r.returncode == 0
                raw_out = (r.stdout.strip().splitlines() or [""])[-1] if ok else (r.stderr.strip().splitlines() or [""])[-1]
                self._access_technical_detail = raw_out[:320]
                if ok:
                    msg = (
                        "Guardian çekirdek koruması kaldırıldı."
                        if uninstall else "Guardian çekirdek koruması kuruldu ve etkinleştirildi."
                    )
                else:
                    msg = (
                        "Sistem yetkilendirmesi verilmedi veya iptal edildi; hiçbir değişiklik yapılmadı."
                        if r.returncode in (126, 127)
                        else "Kurulum tamamlanamadı; teknik ayrıntıları Koruma Ayarları sekmesinden inceleyebilirsiniz."
                    )
                shutil.rmtree(stage, ignore_errors=True)
            except Exception as exc:
                msg = f"Kurulum hazırlanamadı: {type(exc).__name__}"
            self._access_busy = False
            self._status_message = msg
            if ok:
                try:
                    self._guardian.stop_realtime()
                    self._guardian.start_realtime()
                except Exception:
                    pass
            self._schedule_refresh()

        self._start_background(_worker, "jarvis-access-install")

    @Slot()
    def installGuardianAccessMonitor(self) -> None:
        self._run_access_installer(False)

    @Slot()
    def uninstallGuardianAccessMonitor(self) -> None:
        self._run_access_installer(True)

    @Property("QVariantMap", notify=guardianChanged)
    def guardianSecurityInvestigation(self):
        return dict(self._guardian_state.get("security_investigation") or {})

    @Property("QVariantMap", notify=guardianChanged)
    def guardianLastRemediation(self):
        return dict(self._guardian_state.get("last_remediation") or {})

    @Property("QVariantList", notify=guardianChanged)
    def guardianQuarantineItems(self):
        return list(self._guardian_state.get("quarantine") or [])

    @Property("QVariantList", notify=guardianChanged)
    def guardianPermissions(self):
        return list(self._guardian_state.get("permissions") or [])

    @Property("QVariantMap", notify=guardianChanged)
    def guardianFeedState(self):
        return dict(self._guardian_state.get("feed_state") or {})

    @Property("QVariantMap", notify=guardianChanged)
    def guardianLastFileScan(self):
        return dict(self._guardian_state.get("last_file_scan") or {})

    def _emit_scan_progress(self, progress: dict[str, Any]) -> None:
        if self._closed:
            return
        try:
            self._scanProgressUpdated.emit(dict(progress or {}))
        except RuntimeError:
            pass

    @Slot(dict)
    def _apply_scan_progress(self, progress: dict[str, Any]) -> None:
        if self._closed:
            return
        self._scan_progress_cache = dict(progress or {})
        self.scanProgressChanged.emit()

    @Property("QVariantMap", notify=scanProgressChanged)
    def guardianScanProgress(self):
        if self._scan_progress_cache:
            return dict(self._scan_progress_cache)
        return dict(self._guardian_state.get("scan_progress") or {"running": False, "scanned": 0, "total": 0, "current": ""})

    def _emit_security_update_progress(self, progress: dict[str, Any]) -> None:
        if self._closed:
            return
        try:
            self._securityUpdateProgressUpdated.emit(dict(progress or {}))
        except RuntimeError:
            pass

    @Slot(dict)
    def _apply_security_update_progress(self, progress: dict[str, Any]) -> None:
        if self._closed:
            return
        self._security_update_progress_cache = dict(progress or {})
        self.securityUpdateProgressChanged.emit()

    @Property("QVariantMap", notify=securityUpdateProgressChanged)
    def guardianSecurityUpdateProgress(self):
        if self._security_update_progress_cache and (
            self._security_update_progress_cache.get("running")
            or self._security_update_progress_cache.get("status")
        ):
            return dict(self._security_update_progress_cache)
        bulk = (self._guardian_state.get("feed_state") or {}).get("last_bulk_update")
        if isinstance(bulk, dict) and bulk.get("status"):
            return {
                "running": False,
                "completed": 6,
                "total": 6,
                "stage_tr": str(bulk.get("summary_tr") or ""),
                "succeeded": list(bulk.get("succeeded") or []),
                "failed": list(bulk.get("failed") or []),
                "skipped": list(bulk.get("skipped") or []),
                "sources": list(bulk.get("sources") or []),
                "status": str(bulk.get("status") or ""),
                "summary_tr": str(bulk.get("summary_tr") or ""),
                "finished_at_tr": str(bulk.get("finished_at_tr") or ""),
            }
        return dict(self._security_update_progress_cache)

    @Property(bool, notify=securityUpdateProgressChanged)
    def guardianSecurityUpdating(self) -> bool:
        return bool(self._security_update_progress_cache.get("running", False))

    @Property("QVariantMap", notify=guardianChanged)
    def guardianEnginesStatus(self):
        return dict(self._guardian_state.get("engines_status") or {})

    @Property("QVariantMap", notify=guardianChanged)
    def guardianDaemonStatus(self):
        return dict(self._guardian_state.get("daemon_status") or {})

    @Property(str, notify=changed)
    def guardianNextScanText(self) -> str:
        nxt = ""
        for t in (self._tasks or []):
            if not isinstance(t, dict) or t.get("status") != "active":
                continue
            act = t.get("action") if isinstance(t.get("action"), dict) else {}
            if act.get("type") in ("guardian_health_check", "guardian_scan"):
                cand = str(t.get("next_run_tr") or "")
                if cand and (not nxt or cand < nxt):
                    nxt = cand
        return nxt or "Zamanlanmadı (5 dk periyodik koruma açık)"

    @Property(int, notify=guardianChanged)
    def guardianInterval(self) -> int:
        return int(self._guardian_state.get("interval_seconds", 300))

    @Property("QVariantMap", notify=guardianChanged)
    def guardianThresholds(self):
        return dict(self._guardian_state.get("thresholds") or {})

    @Property("QVariantMap", notify=guardianChanged)
    def guardianLastScan(self):
        return dict(self._guardian_state.get("last_scan") or {})

    @Property("QVariantMap", notify=guardianChanged)
    def guardianExtendedCoverage(self):
        last = self._guardian_state.get("last_scan") or {}
        if isinstance(last.get("extended_coverage"), dict) and last["extended_coverage"].get("available"):
            return dict(last["extended_coverage"])
        return dict(self._guardian_state.get("extended_coverage") or {})

    @Property("QVariantMap", notify=guardianChanged)
    def guardianDashboardSummary(self):
        last = self._guardian_state.get("last_scan") or {}
        if isinstance(last.get("dashboard_summary"), dict) and last["dashboard_summary"].get("blocks"):
            return dict(last["dashboard_summary"])
        return dict(self._guardian_state.get("dashboard_summary") or {})

    @Property("QVariantList", notify=guardianChanged)
    def guardianSixBlocks(self):
        dash = self.guardianDashboardSummary
        return list(dash.get("blocks") or [])

    @Property("QVariantMap", notify=guardianChanged)
    def guardianReportManifest(self):
        last = self._guardian_state.get("last_scan") or {}
        if isinstance(last.get("report_manifest"), dict) and last["report_manifest"].get("available_sections"):
            return dict(last["report_manifest"])
        return dict(self._guardian_state.get("report_manifest") or {})

    @Property("QVariantMap", notify=guardianChanged)
    def lastInvestigationContext(self):
        return dict(self._last_investigation_context or {})

    @Property("QVariantList", notify=guardianChanged)
    def guardianHistory(self):
        return list(self._guardian_state.get("history") or [])

    @Property("QVariantList", notify=guardianChanged)
    def guardianCustomRules(self):
        return list(self._guardian_state.get("custom_rules") or [])

    @Property("QVariantList", notify=guardianChanged)
    def guardianIssuesActive(self):
        return list(self._guardian_state.get("issues_active") or [])

    @Property("QVariantList", notify=guardianChanged)
    def guardianIssuesAcknowledged(self):
        return list(self._guardian_state.get("issues_acknowledged") or [])

    @Property("QVariantList", notify=guardianChanged)
    def guardianIssuesResolved(self):
        return list(self._guardian_state.get("issues_resolved") or [])

    @Property("QVariantList", notify=guardianChanged)
    def guardianFollowedSecurityPackages(self):
        sec_notif = self._guardian_state.get("security_notifications") or {}
        return list(sec_notif.get("followed_packages") or [])

    @Property("QVariantList", constant=True)
    def guardianRuleMetrics(self):
        from .agent.guardian import CUSTOM_RULE_METRICS
        return [{"key": k, "label": v[0], "unit": v[1]} for k, v in CUSTOM_RULE_METRICS.items()]

    @Property(bool, notify=changed)
    def busy(self) -> bool:
        return self._busy

    @Property(str, notify=changed)
    def statusMessage(self) -> str:
        return self._status_message

    @Property(str, notify=changed)
    def automationStatusMessage(self) -> str:
        return self._automation_status_message

    @Property(bool, notify=changed)
    def dbusConnected(self) -> bool:
        return self._dbus_connected

    # ---- Qt Slots ----

    @staticmethod
    def _classify_task_category(task: dict[str, Any]) -> tuple[str, str]:
        ttype = str(task.get("task_type") or "")
        steps = list(task.get("steps") or [])
        caps = [str(s.get("capability") or "") for s in steps if isinstance(s, dict)]
        if ttype == "workflow" or len(caps) > 1:
            return "workflow", "İş Akışı"
        if any(c in ("agent.research_summary", "web.fetch_news", "web.search", "research.news_digest") for c in caps):
            return "research", "Araştırma"
        if ttype == "conditional" or any(c == "guardian.scan" for c in caps):
            return "monitor", "İzleme / Koşullu"
        return "reminder", "Hatırlatıcı"

    @staticmethod
    def _extract_items_from_result(result_obj: dict[str, Any] | None) -> list[dict[str, Any]]:
        if not isinstance(result_obj, dict):
            return []
        if isinstance(result_obj.get("items"), list) and result_obj["items"]:
            return [dict(x) for x in result_obj["items"][:8] if isinstance(x, dict)]
        steps = result_obj.get("steps")
        if isinstance(steps, dict):
            out: list[dict[str, Any]] = []
            for st in steps.values():
                if not isinstance(st, dict):
                    continue
                if isinstance(st.get("items"), list):
                    out.extend(dict(x) for x in st["items"][:8] if isinstance(x, dict))
                elif isinstance(st.get("verified_sources"), list):
                    for s in st["verified_sources"][:6]:
                        if isinstance(s, dict) and s.get("url"):
                            out.append({
                                "title": str(s.get("title") or s.get("url"))[:180],
                                "url": str(s.get("url"))[:400],
                                "published": str(s.get("published") or "")[:64],
                                "snippet": "",
                                "item_type": "source",
                                "item_type_label_tr": "Kaynak",
                                "image_url": "",
                                "is_new": False,
                                "source": "",
                            })
            if out:
                return out[:8]
        return []

    @Slot()
    def _ensure_background_scheduler_async(self) -> None:
        if getattr(self, "_ensure_bg_running", False):
            return
        self._ensure_bg_running = True

        def work():
            try:
                res = self._automation.ensure_background_scheduler()
                if res.get("changed"):
                    self._timer_status = dict(res.get("status") or {})
                    self._automation_status_message = (
                        "Arka plan zamanlayıcısı otomatik açıldı: otomasyonlar Yaver kapalıyken de çalışır.")
                    self._schedule_refresh()
            except Exception:
                pass
            finally:
                self._ensure_bg_running = False

        self._start_background(work, "yaver-scheduler-ensure")

    @Slot()
    def refresh(self) -> None:
        raw_tasks = self._automation.store.list_tasks(limit=80)
        if any(t.get("enabled") for t in raw_tasks):
            self._ensure_background_scheduler_async()
        raw_runs = self._automation.store.list_runs(limit=RUNS_PER_PAGE)
        _dnd_note = ("KDE Rahatsız Etme açık: otomasyon bildirimleri ekranda balon olarak çıkmıyor, "
                     "yalnız KDE bildirim geçmişine düşüyor.")
        _last_notified = next((r for r in raw_runs if r.get("notified")), None)
        if _last_notified and (_last_notified.get("result") or {}).get("notification_inhibited"):
            if not self._automation_status_message:
                self._automation_status_message = _dnd_note
        elif self._automation_status_message == _dnd_note:
            self._automation_status_message = ""
        latest_run_items_by_task: dict[str, list[dict[str, Any]]] = {}
        for r in raw_runs:
            tid = str(r.get("task_id") or "")
            if tid and r.get("status") == "completed" and tid not in latest_run_items_by_task:
                ritems = current_results(self._extract_items_from_result(r.get("result")), previous=True)
                if ritems:
                    latest_run_items_by_task[tid] = ritems
        running_ids = {str(run.get("task_id")) for run in raw_runs if run.get("status") == "running"}
        enriched_tasks = []
        title_map: dict[str, str] = {}
        for t in raw_tasks:
            td = dict(t)
            if td.get("claim_token") and str(td.get("id")) in running_ids:
                td.update(status="running", next_run_tr="")
            cat_id, cat_lbl = self._classify_task_category(td)
            td["task_category"] = cat_id
            td["task_category_label_tr"] = cat_lbl
            lr = td.get("last_result") if isinstance(td.get("last_result"), dict) else {}
            items = current_results(self._extract_items_from_result(lr), previous=lr.get("previous_results"))
            td["previous_results"] = bool(lr.get("previous_results") or not items)
            if not items:
                items = latest_run_items_by_task.get(str(td.get("id") or ""), [])
            new_items = [x for x in items if x.get("is_new")]
            seen_items = [x for x in items if not x.get("is_new")]
            td["result_items"] = items
            td["new_result_items"] = new_items
            td["seen_result_items"] = seen_items
            td["new_items_count"] = len(new_items)
            enriched_tasks.append(td)
            title_map[str(td.get("id") or "")] = str(td.get("title") or "")
        self._tasks = enriched_tasks
        def shown(r):
            return dict(
                r,
                task_title=r.get("task_title") or title_map.get(str(r.get("task_id") or ""), "Görev"),
                result_items=self._extract_items_from_result(r.get("result")),
                error_plain_tr=(
                    humanize_error(r.get("error"), fallback="Görev tamamlanamadı.")
                    if str(r.get("error") or "").strip()
                    else ""
                ),
            )

        self._runs = [shown(r) for r in raw_runs]
        for run in self._runs:
            run["cards"], run["caption"] = presentation(run["result_items"], run.get("summary") or "")
        for task in self._tasks:
            items = task["result_items"]
            summary = (task.get("last_result") or {}).get("summary") or ""
            cards, caption = presentation(items, summary)
            if task["previous_results"] and items:
                urls = {i.get("url") for i in items}
                for run in self._runs:
                    if run["task_id"] != task["id"] or not run["cards"] or run["caption"]:
                        continue
                    matching = [dict(i, is_new=False) for i in run["cards"] if i["url"] in urls]
                    if matching:
                        cards = matching
                        break
            task["cards"] = sorted(cards, key=lambda c: not c.get("is_new"))
            # The card already shows what is valid; "no change" belongs to the history tab.
            task["caption"] = "" if cards and caption.startswith("Yeni değişiklik yok") else caption
            ended = (task.get("last_result") or {}).get("ended_items")
            task["ended_cards"] = presentation(ended if isinstance(ended, list) else [], "")[0]
        history = self._automation.store.run_history(offset=self._run_page * RUNS_PER_PAGE, limit=RUNS_PER_PAGE)
        self._run_total = history["total"]
        listed = self._runs
        if self._run_page:
            listed = [shown(r) for r in history["runs"]]
            for run in listed:
                run["cards"], run["caption"] = presentation(run["result_items"], run.get("summary") or "")
        self._run_groups = group_runs(listed)
        if not getattr(self, "_units_migrated", False):
            self._units_migrated = True
            try:
                self._automation.migrate_systemd_units()
            except Exception:
                pass
        self._timer_status = self._automation.systemd_timer_status()
        self._guardian_state = self._guardian.status_summary()
        self._sync_guardian_timer()
        self.changed.emit()
        self.guardianChanged.emit()

    @staticmethod
    def _build_schedule_and_condition(data: dict[str, Any]) -> tuple[str, dict[str, Any], dict[str, Any]]:
        """Build (task_type, schedule, condition) from structured UI form payload."""
        from datetime import datetime
        from .agent.automation import TZ_ISTANBUL, to_iso_utc

        mode = str(data.get("schedule_mode") or data.get("schedule_kind") or "once").strip().lower()
        time_hhmm = str(data.get("time_hhmm") or "09:00").strip() or "09:00"
        unit_mult = {"seconds": 1, "minutes": 60, "hours": 3600, "days": 86400}
        unit = str(data.get("duration_unit") or "minutes").strip().lower()
        mult = unit_mult.get(unit, 60)
        dur_val = max(1, int(data.get("duration_value") or 1))
        cond: dict[str, Any] = {}

        if mode in LOGIN_SCHEDULES:
            return "recurring", {"kind": mode}, {}
        if mode == "immediate":
            return "one_time", {"kind": "immediate"}, {}
        if mode == "once":
            once_sub = str(data.get("once_mode") or "delay").strip().lower()
            if once_sub == "datetime" and str(data.get("date_iso") or "").strip():
                date_s = str(data["date_iso"]).strip()
                try:
                    # Accept YYYY-MM-DD or DD.MM.YYYY
                    if "." in date_s:
                        d_part = datetime.strptime(date_s, "%d.%m.%Y").date()
                    else:
                        d_part = datetime.strptime(date_s, "%Y-%m-%d").date()
                    hh, mm = (time_hhmm.split(":") + ["0"])[:2]
                    dt_tr = datetime(d_part.year, d_part.month, d_part.day, max(0, min(23, int(hh))), max(0, min(59, int(mm))), tzinfo=TZ_ISTANBUL)
                    return "one_time", {"kind": "once", "run_at": to_iso_utc(dt_tr)}, {}
                except Exception:
                    pass
            return "one_time", {"kind": "once", "delay_seconds": max(5, dur_val * mult)}, {}
        if mode == "daily":
            return "recurring", {"kind": "daily", "time_hhmm": time_hhmm}, {}
        if mode == "weekly":
            raw_days = data.get("days_of_week")
            days = sorted({int(d) % 7 for d in raw_days}) if isinstance(raw_days, list) and raw_days else [0]
            return "recurring", {"kind": "weekly", "days_of_week": days, "time_hhmm": time_hhmm}, {}
        if mode == "monthly":
            dom = max(1, min(31, int(data.get("day_of_month") or 1)))
            return "recurring", {"kind": "monthly", "day_of_month": dom, "time_hhmm": time_hhmm}, {}
        if mode == "interval":
            return "recurring", {"kind": "interval", "interval_seconds": max(30, dur_val * mult)}, {}
        if mode == "conditional":
            metric = str(data.get("condition_metric") or "cpu_temp_c").strip()
            op = str(data.get("condition_op") or ">=").strip()
            cond = {"metric": metric, "op": op}
            if metric not in ("network_online", "file_exists"):
                limit = finite_number(data.get("condition_threshold") or 85)
                if limit is None:
                    raise ValueError("Koşul eşiği bir sayı olmalı.")
                cond["threshold"] = limit
            elif metric == "file_exists":
                cond["path"] = str(data.get("condition_path") or "")
            return "conditional", {"kind": "interval", "interval_seconds": max(30, dur_val * mult)}, cond
        return "one_time", {"kind": "once", "delay_seconds": 60}, {}

    @Slot(str)
    def createTaskFromForm(self, payload_json: str) -> None:
        try:
            data = json.loads(payload_json) if payload_json else {}
            title = str(data.get("title") or "").strip()
            description = str(data.get("description") or "").strip()
            task_type, sched, cond = self._build_schedule_and_condition(data)
            notify_desktop = bool(data.get("notify_desktop", True))
            notify_spoken = bool(data.get("notify_spoken", False))
            task = self._automation.store.create_task(
                title=title,
                description=description,
                task_type=task_type,
                schedule=sched,
                condition=cond,
                misfire_policy=str(data.get("misfire_policy") or "run_once"),
                notify_desktop=notify_desktop,
                notify_spoken=notify_spoken,
                created_by="user",
            )
            self._automation_status_message = f"Görev oluşturuldu: {title}"
            self.refresh()
            if sched.get("kind") == "immediate" and task and task.get("id"):
                self.runNow(str(task["id"]))
                return
        except Exception as exc:
            self._automation_status_message = f"Görev oluşturulamadı: {humanize_error(exc, fallback='Girilen bilgileri kontrol edin.')}"
            self.refresh()

    @Slot(str, str)
    def editTaskFromForm(self, task_id: str, payload_json: str) -> None:
        try:
            data = json.loads(payload_json) if payload_json else {}
            patch: dict[str, Any] = {}
            if str(data.get("title") or "").strip():
                patch["title"] = str(data["title"]).strip()
            if "description" in data:
                patch["description"] = str(data.get("description") or "").strip()
            if "schedule_mode" in data:
                task_type, sched, cond = self._build_schedule_and_condition(data)
                patch["task_type"] = task_type
                patch["schedule"] = sched
                patch["condition"] = cond
            if "misfire_policy" in data:
                patch["misfire_policy"] = data["misfire_policy"]
            if "notify_desktop" in data:
                patch["notify_desktop"] = bool(data["notify_desktop"])
            if "notify_spoken" in data:
                patch["notify_spoken"] = bool(data["notify_spoken"])
            res = self._automation.store.update_task(task_id, patch)
            self._automation_status_message = "Görev güncellendi." if res else "Görev bulunamadı."
        except Exception as exc:
            self._automation_status_message = f"Görev güncellenemedi: {humanize_error(exc, fallback='Girilen bilgileri kontrol edin.')}"
        self.refresh()

    @Slot(str)
    def removeGuardianRule(self, rule_id: str) -> None:
        ok = self._guardian.remove_custom_rule(rule_id)
        self._status_message = "İzleme kuralı silindi." if ok else "İzleme kuralı bulunamadı."
        self.refresh()

    @Slot(str, str, str, str, int, bool, bool)
    def createQuickTask(
        self,
        title: str,
        description: str,
        task_type: str,
        schedule_kind: str,
        interval_or_delay_s: int,
        notify_desktop: bool,
        notify_spoken: bool,
    ) -> None:
        sched: dict[str, Any] = {"kind": schedule_kind or "once"}
        if sched["kind"] == "interval":
            sched["interval_seconds"] = max(30, int(interval_or_delay_s or 300))
        elif sched["kind"] == "daily":
            sched["time_hhmm"] = "09:00"
        else:
            sched["delay_seconds"] = max(5, int(interval_or_delay_s or 60))
        try:
            self._automation.store.create_task(
                title=title,
                description=description,
                task_type=task_type or "one_time",
                schedule=sched,
                notify_desktop=bool(notify_desktop),
                notify_spoken=bool(notify_spoken),
                created_by="user",
            )
            self._automation_status_message = f"Görev oluşturuldu: {title}"
        except Exception as exc:
            self._automation_status_message = f"Görev oluşturulamadı: {humanize_error(exc, fallback='Girilen bilgileri kontrol edin.')}"
        self.refresh()

    @Slot(str, str, str)
    def editTask(self, task_id: str, title: str, description: str) -> None:
        res = self._automation.store.update_task(task_id, {"title": title, "description": description})
        self._automation_status_message = "Görev güncellendi." if res else "Görev bulunamadı."
        self.refresh()

    @Slot(str)
    def pauseTask(self, task_id: str) -> None:
        self._automation.store.update_task(task_id, {"enabled": False, "status": "paused"})
        self._automation_status_message = "Görev duraklatıldı."
        self.refresh()

    @Slot(str)
    def resumeTask(self, task_id: str) -> None:
        self._automation._cap_control_task({"task_id": task_id, "action": "resume"}, {}, None)
        self._automation_status_message = "Görev sürdürüldü."
        self.refresh()

    @Slot(str)
    def deleteTask(self, task_id: str) -> None:
        self._automation.store.delete_task(task_id)
        self._automation_status_message = "Görev silindi."
        self.refresh()

    @Slot(str)
    def cancelTask(self, task_id: str) -> None:
        self._automation.cancel_task(task_id)
        self._automation_status_message = "Görev iptal edildi."
        self.refresh()

    @Slot(str)
    def runNow(self, task_id: str) -> None:
        self._busy = True
        self._automation_status_message = "Görev çalıştırılıyor…"
        self.changed.emit()

        def _worker():
            try:
                res = self._automation.execute_task(task_id, trigger_source="manual")
                self._automation_status_message = str(res.get("summary") or res.get("error") or "Görev sonucu doğrulanamadı.")
            finally:
                self._busy = False
                self._schedule_refresh()

        self._start_background(_worker, "jarvis-auto-run")

    @Slot(str)
    def retryTask(self, task_id: str) -> None:
        self._busy = True
        self._automation_status_message = "Görev yeniden deneniyor…"
        self.changed.emit()

        def _worker():
            try:
                res = self._automation.retry_task(task_id, approve=False)
                self._automation_status_message = str(res.get("summary") or res.get("error") or "Yeniden denendi.")
            finally:
                self._busy = False
                self._schedule_refresh()

        self._start_background(_worker, "jarvis-auto-retry")

    @Slot(str)
    def approveTask(self, task_id: str) -> None:
        self._busy = True
        self._automation_status_message = "Onaylanan adım çalıştırılıyor…"
        self.changed.emit()

        def _worker():
            try:
                res = self._automation.retry_task(task_id, approve=True)
                self._automation_status_message = str(res.get("summary") or res.get("error") or "Onaylı çalıştırma bitti.")
            finally:
                self._busy = False
                self._schedule_refresh()

        self._start_background(_worker, "jarvis-auto-approve")

    @Slot(bool)
    def setBackgroundTimer(self, enabled: bool) -> None:
        self._automation.set_background_opt_out(not bool(enabled))
        self._timer_status = self._automation.set_systemd_timer_enabled(bool(enabled))
        self._automation_status_message = self._timer_status.get("note_tr", "")
        self.refresh()

    @Slot(bool)
    def setHealthPageActive(self, active: bool) -> None:
        val = bool(active)
        if self._health_page_active != val:
            self._health_page_active = val
            self._sync_live_timer()

    @Slot(bool)
    def setSecurityPageActive(self, active: bool) -> None:
        val = bool(active)
        if self._security_page_active != val:
            self._security_page_active = val
            self._sync_live_timer()

    @Slot(str)
    @Slot(str, bool)
    def remediateGuardianIssue(self, key: str, approved: bool = False) -> None:
        self._busy = True
        self._status_message = "Sorun yeniden doğrulanıyor ve çözüm hazırlanıyor…"
        self.changed.emit()

        def _worker():
            try:
                res = self._guardian.remediate_issue(str(key), approved=bool(approved))
                self._status_message = str(res.get("title_tr") or res.get("summary_tr") or "Çözüm değerlendirildi.")
            except Exception as exc:
                self._status_message = f"Çözüm uygulanamadı: {humanize_error(exc, fallback='Beklenmeyen bir hata oluştu.')}"
            finally:
                self._busy = False
                self._schedule_refresh()

        self._start_background(_worker, "jarvis-guardian-remediate")

    @Slot(str)
    def rollbackGuardianRemediation(self, remediation_id: str) -> None:
        self._busy = True
        self._status_message = "Çözüm işlemi geri alınıyor…"
        self.changed.emit()

        def _worker():
            try:
                res = self._guardian.rollback_remediation(str(remediation_id))
                self._status_message = str(res.get("summary_tr") or "Geri alma tamamlandı.")
            except Exception as exc:
                self._status_message = f"Geri alma başarısız: {humanize_error(exc, fallback='Beklenmeyen bir hata oluştu.')}"
            finally:
                self._busy = False
                self._schedule_refresh()

        self._start_background(_worker, "jarvis-guardian-rollback")

    @Slot()
    def clearGuardianRemediation(self) -> None:
        self._guardian._last_remediation = {}
        self.refresh()

    @Slot(str)
    def restoreQuarantineItem(self, item_id: str) -> None:
        self._busy = True
        self._status_message = "Karantinadaki dosya geri yükleniyor…"
        self.changed.emit()

        def _worker():
            try:
                res = self._guardian.restore_quarantine_item(str(item_id))
                self._status_message = str(res.get("summary_tr") or "Karantinadaki dosya geri yüklendi.")
            except Exception as exc:
                self._status_message = f"Geri yükleme başarısız: {humanize_error(exc, fallback='Dosya geri yüklenemedi.')}"
            finally:
                self._busy = False
                self._schedule_refresh()

        self._start_background(_worker, "jarvis-quarantine-restore")

    @Slot(str, bool)
    def deleteQuarantineItem(self, item_id: str, confirmed: bool = False) -> None:
        if not confirmed:
            self._status_message = "Kalıcı silme için açık onay gereklidir."
            self.changed.emit()
            return
        self._busy = True
        self._status_message = "Karantinadaki dosya kalıcı olarak siliniyor…"
        self.changed.emit()

        def _worker():
            try:
                res = self._guardian.delete_quarantine_item(str(item_id), confirmed=True)
                self._status_message = str(res.get("summary_tr") or "Karantinadaki dosya kalıcı olarak silindi.")
            except Exception as exc:
                self._status_message = f"Kalıcı silme başarısız: {humanize_error(exc, fallback='Dosya silinemedi.')}"
            finally:
                self._busy = False
                self._schedule_refresh()

        self._start_background(_worker, "jarvis-quarantine-delete")

    @Slot(str)
    def acknowledgeGuardianIssue(self, key: str) -> None:
        ok = self._guardian.acknowledge_issue(key)
        self._status_message = "Doğrulandı. Önem derecesi artarsa yeniden bildirilir." if ok else "Bulgu bulunamadı veya zaten kapalı."
        self.refresh()

    @Slot(str, bool)
    def setGuardianRuleEnabled(self, rule_id: str, enabled: bool) -> None:
        ok = self._guardian.update_custom_rule(rule_id, {"enabled": bool(enabled)})
        self._status_message = ("İzleme kuralı etkinleştirildi." if enabled else "İzleme kuralı duraklatıldı.") if ok else "İzleme kuralı bulunamadı."
        self.refresh()

    @Slot(str, "QVariantMap")
    def updateGuardianRule(self, rule_id: str, changes) -> None:
        ok = self._guardian.update_custom_rule(rule_id, dict(changes or {}))
        self._status_message = "İzleme kuralı güncellendi." if ok else "Kural güncellenemedi: değerleri kontrol edin."
        self.refresh()

    @Slot("QVariantMap")
    def createGuardianRule(self, data) -> None:
        d = dict(data or {})
        try:
            self._guardian.add_custom_rule(
                title=str(d.get("title") or ""), metric=str(d.get("metric") or ""), op=str(d.get("op") or ">="),
                threshold=float(d.get("threshold")), severity=str(d.get("severity") or "high"),
                sustained_seconds=int(d.get("sustained_seconds") or 0), cooldown_seconds=int(d.get("cooldown_seconds") or 600),
                enable_guardian=False,
            )
            self._status_message = "İzleme kuralı eklendi."
        except (TypeError, ValueError) as exc:
            self._status_message = f"Kural eklenemedi: {humanize_error(exc, fallback='Girilen değerleri kontrol edin.')}"
        self.refresh()

    @Slot(bool)
    def setGuardianEnabled(self, enabled: bool) -> None:
        self._guardian.update_config({"enabled": bool(enabled)})
        self._sync_guardian_timer()
        self._status_message = "Sistem sağlığı ve güvenlik izleme açıldı." if enabled else "Sistem sağlığı ve güvenlik izleme kapatıldı."
        self.refresh()
        if enabled and not self._guardian._last_scan:
            self.runGuardianScan()

    @Slot(bool)
    def setGuardianRealtimeEnabled(self, enabled: bool) -> None:
        self._guardian.update_config({"realtime_enabled": bool(enabled)})
        self._sync_guardian_timer()
        self._status_message = (
            "Temel gerçek zamanlı güvenlik izlemesi açıldı (parola, sistem bütünlüğü, ağ)."
            if enabled else "Temel gerçek zamanlı güvenlik izlemesi duraklatıldı."
        )
        self.refresh()

    @Slot(bool)
    def setGuardianAntivirusRealtimeEnabled(self, enabled: bool) -> None:
        self._guardian.update_config({"antivirus_realtime_enabled": bool(enabled)})
        self._status_message = (
            "Anlık antivirüs dosya ve indirme taraması açıldı."
            if enabled else "Anlık antivirüs dosya ve indirme taraması kapatıldı; tarama işçisi durduruldu."
        )
        self.refresh()

    @Slot(str, str, int, int)
    def setGuardianScanSchedule(self, kind: str, frequency: str, hour: int = 13, weekday: int = 6) -> None:
        k = "full" if str(kind or "").strip().casefold() == "full" else "quick"
        freq = str(frequency or "").strip().casefold()
        enabled = freq != "off"
        payload: dict[str, Any] = {
            "enabled": enabled,
            "frequency": freq if enabled else ("weekly" if k == "full" else "daily"),
            "hour": max(0, min(23, int(hour))),
            "minute": 0,
        }
        if k == "full":
            payload["weekday"] = max(0, min(6, int(weekday)))
        self._guardian.update_config({f"{k}_scan_schedule": payload})
        label = "Tam tarama" if k == "full" else "Hızlı tarama"
        freq_tr = {
            "off": "kapatıldı",
            "daily": "günlük",
            "every_3_days": "3 günde bir",
            "weekly": "haftalık",
            "biweekly": "2 haftada bir",
            "monthly": "aylık",
        }.get(freq, freq)
        self._status_message = (
            f"{label} zamanlaması kapatıldı."
            if not enabled else f"{label} zamanlaması güncellendi ({freq_tr}, {payload['hour']:02d}:00)."
        )
        self.refresh()

    @Slot(bool)
    def setGuardianSpokenCritical(self, enabled: bool) -> None:
        self._guardian.update_config({"notify_spoken_critical": bool(enabled)})
        self._status_message = "Kritik olaylarda sesli uyarı açıldı." if enabled else "Kritik olaylarda sesli uyarı kapatıldı."
        self.refresh()

    @Slot()
    def runSecurityInvestigation(self) -> None:
        self._busy = True
        self._status_message = "Çalışan süreçler, bağlantılar ve kalıcılık inceleniyor…"
        self.changed.emit()

        def _worker():
            try:
                res = self._guardian.run_security_investigation()
                sus = len((res.get("suspicious") or [])) if isinstance(res, dict) else 0
                self._status_message = (
                    f"Süreç ve ağ incelemesi bitti: {sus} şüpheli bulgu."
                    if sus else "Süreç ve ağ incelemesi bitti: görülebilen alanlarda şüpheli bulgu yok."
                )
            finally:
                self._busy = False
                self._schedule_refresh()

        self._start_background(_worker, "jarvis-security-investigate")

    @Slot(float, float, float, float)
    def updateGuardianThresholds(self, cpu_warn: float, gpu_warn: float, disk_warn: float, ram_avail_warn: float) -> None:
        try:
            self._guardian.update_config({
                "thresholds": {
                    "cpu_temp_warn_c": cpu_warn,
                    "gpu_edge_warn_c": gpu_warn,
                    "disk_used_pct_warn": disk_warn,
                    "ram_avail_pct_warn": ram_avail_warn,
                }
            })
            self._status_message = "İzleme eşikleri güncellendi."
        except ValueError as exc:
            self._status_message = f"Eşikler kaydedilmedi, eski değerler geçerli: {exc}"
        self.refresh()

    @Slot()
    def runGuardianScan(self) -> None:
        self._busy = True
        self._status_message = "Sistem sağlığı ve güvenlik taraması çalışıyor…"
        self.changed.emit()

        def _worker():
            try:
                res = self._guardian.run_scan(manual=True, include_vulnerabilities=True)
                self._status_message = str(res.get("summary_tr") or "Tarama tamamlandı.")
                self._scan_summary_shown = self._status_message
            finally:
                self._busy = False
                self._schedule_refresh()

        self._start_background(_worker, "jarvis-guardian-scan")

    @Slot()
    def runAuthorizedSmartScan(self) -> None:
        """Explicit user-triggered Polkit SMART inspection (NEVER unattended)."""
        self._busy = True
        self._status_message = "Yetkili SMART incelemesi için KDE Polkit onayı bekleniyor…"
        self.changed.emit()

        def _worker():
            try:
                res = self._guardian.request_authorized_smart_inspection()
                if res.get("ok"):
                    self._guardian.run_scan(manual=True, include_vulnerabilities=False)
                    self._status_message = "Yetkili SMART verisi alındı ve Guardian kapsamı güncellendi."
                else:
                    self._status_message = str(res.get("error") or "Yetkili SMART incelemesi tamamlanamadı.")
            finally:
                self._busy = False
                self._schedule_refresh()

        self._start_background(_worker, "jarvis-guardian-smart")

    # ---- Enhanced Guardian Actions: File Scans, Scoped Permissions, Feed Updates & AI Investigation ----

    @Slot(str, str)
    def runMalwareScan(self, mode: str = "quick", custom_path: str = "") -> None:
        m = str(mode or "quick").strip().casefold()
        raw = str(custom_path or "").strip()
        if raw.startswith("file:"):
            from PySide6.QtCore import QUrl
            raw = QUrl(raw).toLocalFile()  # Portal file/folder chooser result
        custom = [raw] if raw else None
        if m == "custom" and not custom:
            self._status_message = "Özel tarama için bir dosya veya klasör yolu seçin."
            self.changed.emit()
            return
        self._busy = True
        labels = {"quick": "Hızlı tarama", "full": "Tam tarama", "custom": "Özel tarama", "scheduled": "Zamanlanmış tarama"}
        self._status_message = f"{labels.get(m, 'Güvenlik taraması')} çalışıyor…"
        self.changed.emit()

        def _worker():
            try:
                res = self._guardian.run_malware_scan(m, custom_paths=custom)
                self._status_message = str(res.get("summary_tr") or "Tarama tamamlandı.")
            except Exception as exc:
                self._status_message = f"Tarama tamamlanamadı: {humanize_error(exc, fallback='Güvenlik taraması sırasında hata oluştu.')}"
            finally:
                self._busy = False
                self._schedule_refresh()

        self._start_background(_worker, f"jarvis-guardian-filescan-{m}")

    @Slot(str, result=str)
    def localPathFromUrl(self, url: str) -> str:
        from PySide6.QtCore import QUrl
        raw = str(url or "")
        return QUrl(raw).toLocalFile() if raw.startswith("file:") else raw

    @Slot()
    def stopMalwareScan(self) -> None:
        if self._guardian.stop_malware_scan():
            self._status_message = "Tarama durduruluyor…"
            self.guardianChanged.emit()

    @Slot(bool)
    def setGuardianContinuousDaemon(self, enabled: bool) -> None:
        from .agent.guardian_daemon import install_daemon_service, uninstall_daemon_service
        base = self._guardian.runtime_dir.parent if self._guardian.runtime_dir.name == "actions" else self._guardian.runtime_dir
        try:
            if enabled:
                self._guardian.stop_realtime()
                res = install_daemon_service(base, start_now=True)
                self._status_message = "Kesintisiz arka plan Guardian koruması etkinleştirildi (Yaver kapalıyken ve açılışta çalışır)." if res.get("ok") else "Arka plan koruması başlatılamadı."
            else:
                uninstall_daemon_service(base)
                if self._guardian.get_config().get("realtime_enabled", True):
                    self._guardian.start_realtime()
                self._status_message = "Arka plan Guardian hizmeti kapatıldı; koruma yalnızca Yaver açıkken sürer."
        except Exception as exc:
            self._status_message = f"Arka plan koruması ayarlanamadı: {humanize_error(exc, fallback='Hizmet ayarı değiştirilemedi.')}"
        self.refresh()

    @Slot(bool)
    def setGuardianEngineAutoUpdate(self, enabled: bool) -> None:
        self._guardian.configure_threat_feeds({"engine_auto_update_enabled": bool(enabled)})
        self._status_message = (
            "Guardian tarama motoru (YARA-X) otomatik güncellemesi açıldı (PyPI SHA-256 + öz-test + geri dönüş)."
            if enabled else "Guardian tarama motoru otomatik güncellemesi duraklatıldı."
        )
        self.refresh()

    @Slot(str)
    def saveAbuseChApiKey(self, raw_key: str) -> None:
        key = str(raw_key or "").strip()
        try:
            from .credentials import SecretStore
            SecretStore().store("abuse-ch", key)
            self._guardian.configure_threat_feeds({"abuse_ch_enabled": True})
            self._status_message = "abuse.ch Auth-Key KWallet güvenli deposuna kaydedildi (ThreatFox, MalwareBazaar ve URLhaus etkin)."
        except Exception as exc:
            self._status_message = f"abuse.ch anahtarı kaydedilemedi: {humanize_error(exc, fallback='Güvenli parola kasasına erişilemedi.')}"
        self.refresh()

    @Slot()
    def clearAbuseChApiKey(self) -> None:
        try:
            from .credentials import SecretStore
            SecretStore().clear("abuse-ch")
            self._guardian.configure_threat_feeds({"abuse_ch_enabled": False})
            self._status_message = "abuse.ch Auth-Key güvenli depodan silindi."
        except Exception as exc:
            self._status_message = f"abuse.ch anahtarı silinemedi: {humanize_error(exc, fallback='Güvenli parola kasasına erişilemedi.')}"
        self.refresh()

    @Slot(str, str)
    def scheduleGuardianScan(self, frequency: str = "daily", time_str: str = "21:00") -> None:
        """Create a recurring background Guardian security scan via existing AutomationService."""
        freq = "weekly" if str(frequency or "").strip().casefold() == "weekly" else "daily"
        hhmm = str(time_str or "21:00").strip()
        try:
            parts = hhmm.split(":")
            hh = max(0, min(23, int(parts[0])))
            mm = max(0, min(59, int(parts[1]) if len(parts) > 1 else 0))
        except (ValueError, IndexError):
            hh, mm = 21, 0
        spec = {"kind": freq, "hour": hh, "minute": mm}
        if freq == "weekly":
            spec["weekday"] = 6  # Pazar
        try:
            self._automation.create_task(
                title=f"Zamanlanmış Guardian Güvenlik Taraması ({'Haftalık' if freq == 'weekly' else 'Günlük'} {hh:02d}:{mm:02d})",
                schedule=spec,
                action={"type": "guardian_health_check", "include_vulnerabilities": True},
                description="Yaver kapalıyken de çalışan sıfır-kotalı otomatik Guardian güvenlik ve tehdit taraması.",
                missed_policy="coalesce",
            )
            self._status_message = f"Zamanlanmış Guardian taraması oluşturuldu ({hh:02d}:{mm:02d})."
        except Exception as exc:
            self._status_message = f"Zamanlanmış tarama oluşturulamadı: {humanize_error(exc, fallback='Ayarları kontrol edin.')}"
        self.refresh()

    @Slot()
    def updateGuardianFeeds(self) -> None:
        self.updateGuardianSecurity()

    @Slot()
    def updateGuardianSecurity(self) -> None:
        if self._security_update_progress_cache.get("running"):
            return
        self._busy = True
        self._security_update_progress_cache = {
            "running": True,
            "completed": 0,
            "total": 6,
            "stage_tr": "Güvenlik kaynakları hazırlanıyor…",
            "succeeded": [],
            "failed": [],
            "skipped": [],
            "sources": [],
            "status": "running",
            "summary_tr": "",
            "finished_at_tr": "",
        }
        self._status_message = ""
        self.changed.emit()
        self.securityUpdateProgressChanged.emit()

        def _worker():
            try:
                res = self._guardian.update_all_security(force=True, allow_network=True)
                self._status_message = str((res or {}).get("summary_tr") or "Güvenlik veritabanı güncellemesi tamamlandı.")
                if isinstance(res, dict) and res.get("ok"):
                    net_ok = (
                        os.environ.get("YAVER_SIMULATE_OFFLINE") != "1"
                        and str(res.get("status") or "") not in ("offline", "error")
                    )
                    if net_ok and not res.get("coverage_refresh") and hasattr(self._guardian, "refresh_stale_coverage_caches"):
                        try:
                            res["coverage_refresh"] = self._guardian.refresh_stale_coverage_caches(allow_network=True)
                        except Exception:
                            pass
                    try:
                        self._guardian.run_scan(manual=False, include_vulnerabilities=True, allow_network=False)
                    except Exception:
                        pass
            except Exception as exc:
                err_msg = f"Güvenlik güncellemesi tamamlanamadı: {humanize_error(exc, fallback='Kaynaklara şu an ulaşılamadı.')}"
                self._status_message = err_msg
                self._emit_security_update_progress({
                    "running": False,
                    "completed": 6,
                    "total": 6,
                    "stage_tr": err_msg,
                    "succeeded": [],
                    "failed": [{"id": "bulk", "label_tr": "Güvenlik Güncellemesi", "status": "failed", "detail_tr": humanize_error(exc, fallback="Kaynaklara ulaşılamadı.", max_len=100)}],
                    "skipped": [],
                    "sources": [],
                    "status": "error",
                    "summary_tr": err_msg,
                    "finished_at_tr": "",
                })
            finally:
                self._busy = False
                self._schedule_refresh()

        self._start_background(_worker, "jarvis-guardian-security-update")

    @Slot()
    def rollbackGuardianFeeds(self) -> None:
        res = self._guardian.rollback_threat_feeds()
        self._status_message = str(res.get("error") or (res.get("state") or {}).get("last_message_tr") or "Önceki veritabanı geri yüklendi.")
        self.refresh()

    @Slot(bool)
    def setGuardianFeedAutoUpdate(self, enabled: bool) -> None:
        self._guardian.configure_threat_feeds({"auto_update_enabled": bool(enabled)})
        self._status_message = (
            "Otomatik tehdit veritabanı güncellemeleri açıldı (Yaver kapalıyken de çalışır)."
            if enabled else "Otomatik tehdit veritabanı güncellemeleri duraklatıldı."
        )
        self.refresh()

    @Slot(bool)
    def setGuardianYaraForgeEnabled(self, enabled: bool) -> None:
        self._guardian.configure_threat_feeds({"yara_forge_enabled": bool(enabled)})
        self._status_message = (
            "YARA-Forge Core kural akışı etkinleştirildi (SHA-256 doğrulamalı)."
            if enabled else "YARA-Forge Core kural akışı kapatıldı."
        )
        self.refresh()

    @Slot(str)
    def allowGuardianIssueOnce(self, key: str) -> None:
        res = self._guardian.grant_permission_for_issue(str(key), grant_type="once")
        self._status_message = str(res.get("summary_tr") or "")
        self.refresh()

    @Slot(str)
    def allowGuardianIssueAlways(self, key: str) -> None:
        res = self._guardian.grant_permission_for_issue(str(key), grant_type="always")
        self._status_message = str(res.get("summary_tr") or "")
        self.refresh()

    @Slot(str)
    def blockGuardianIssue(self, key: str) -> None:
        res = self._guardian.block_issue(str(key))
        self._status_message = str(res.get("summary_tr") or "")
        self.refresh()

    @Slot(str)
    def quarantineGuardianIssue(self, key: str) -> None:
        self._busy = True
        self._status_message = "Dosya güvenli karantina kasasına taşınıyor…"
        self.changed.emit()

        def _worker():
            try:
                res = self._guardian.quarantine_issue_file(str(key))
                self._status_message = str(res.get("summary_tr") or "Karantina işlemi tamamlandı.")
            except Exception as exc:
                self._status_message = f"Karantina başarısız: {humanize_error(exc, fallback='Dosya karantinaya taşınamadı.')}"
            finally:
                self._busy = False
                self._schedule_refresh()

        self._start_background(_worker, "jarvis-guardian-quarantine")

    @Slot(str)
    def dismissGuardianIssue(self, key: str) -> None:
        res = self._guardian.dismiss_issue(str(key))
        self._status_message = str(res.get("summary_tr") or "")
        self.refresh()

    @Slot(str)
    def dismissAllGuardianIssues(self, domain: str) -> None:
        res = self._guardian.dismiss_all_issues(str(domain or "security"))
        self._status_message = str(res.get("summary_tr") or "")
        self.refresh()

    @Slot(str)
    def deleteGuardianHistoryIssue(self, key: str) -> None:
        res = self._guardian.delete_history_issue(str(key))
        self._status_message = str(res.get("summary_tr") or "")
        self.refresh()

    @Slot(str)
    def deleteGuardianHistoryLog(self, finding_id: str) -> None:
        res = self._guardian.delete_history_log(str(finding_id))
        self._status_message = str(res.get("summary_tr") or "")
        self.refresh()

    @Slot(str)
    def clearGuardianHistory(self, domain: str) -> None:
        res = self._guardian.clear_history(str(domain or "all"))
        self._status_message = str(res.get("summary_tr") or "")
        self.refresh()

    @Slot(str)
    def revokeGuardianPermission(self, perm_id: str) -> None:
        res = self._guardian.revoke_permission(str(perm_id))
        self._status_message = str(res.get("summary_tr") or "")
        self.refresh()

    def _emit_investigation_bundle(self, bundle: dict[str, Any], *, status_ok_tr: str, empty_err_tr: str) -> None:
        prompt = str((bundle or {}).get("prompt") or "").strip()
        if not prompt:
            self._status_message = empty_err_tr
            self.changed.emit()
            return
        self._last_investigation_context = dict(bundle)
        self._status_message = status_ok_tr
        self.changed.emit()
        self.guardianChanged.emit()
        self.investigationContextRequested.emit(prompt, dict(bundle))
        self.investigationRequested.emit(prompt)

    @Slot(str)
    def investigateGuardianIssueWithYaver(self, key: str) -> None:
        def work():
            bundle = self._guardian.build_investigation_bundle("issue", target_id=str(key))
            if not self._closed:
                self._issueInvestigationReady.emit(bundle)

        self._start_background(work, "yaver-guardian-issue")

    @Slot(dict)
    def _finish_issue_investigation(self, bundle):
        if self._closed:
            return
        self._emit_investigation_bundle(
            bundle,
            status_ok_tr="Uyarı tam Muhafız bağlamıyla Yaver sohbetinde incelemeye açılıyor…",
            empty_err_tr="İncelenecek uyarı bulunamadı.",
        )

    @Slot(str)
    def investigateGuardianCardWithYaver(self, card_id: str) -> None:
        bundle = self._guardian.build_investigation_bundle("card", target_id=str(card_id))
        self._emit_investigation_bundle(
            bundle,
            status_ok_tr="Bölüm tam Muhafız bağlamıyla Yaver sohbetinde incelemeye açılıyor…",
            empty_err_tr="Bu bölüm için inceleme şablonu bulunamadı.",
        )

    @Slot(str)
    def investigateGuardianBlockWithYaver(self, block_id: str) -> None:
        bundle = self._guardian.build_investigation_bundle("block", target_id=str(block_id))
        self._emit_investigation_bundle(
            bundle,
            status_ok_tr="Güvenlik bloğu tam Muhafız bağlamıyla Yaver sohbetinde incelemeye açılıyor…",
            empty_err_tr="Bu güvenlik bloğu bulunamadı.",
        )

    @Slot()
    def investigateGuardianOverviewWithYaver(self) -> None:
        bundle = self._guardian.build_investigation_bundle("overview")
        self._emit_investigation_bundle(
            bundle,
            status_ok_tr="Güncel Muhafız raporu tam bağlamıyla Yaver sohbetinde incelemeye açılıyor…",
            empty_err_tr="Muhafız raporu hazırlanamadı.",
        )

    @Slot(str)
    def investigateQuarantineItemWithYaver(self, item_id: str) -> None:
        bundle = self._guardian.build_investigation_bundle("quarantine", target_id=str(item_id))
        self._emit_investigation_bundle(
            bundle,
            status_ok_tr="Karantina öğesi tam Muhafız bağlamıyla Yaver sohbetinde incelemeye açılıyor…",
            empty_err_tr="İncelenecek karantina öğesi bulunamadı.",
        )

    @Slot(str)
    @Slot(str, str)
    def followSecurityUpdate(self, package: str, card_key: str = "") -> None:
        pkg = str(package or "").strip()
        if not pkg:
            return
        try:
            res = self._guardian.follow_security_update(pkg, card_key=str(card_key or ""))
            self._status_message = str(res.get("summary_tr") or f"«{pkg}» için güvenlik düzeltmesi takibe alındı.")
        except Exception as exc:
            self._status_message = f"Güvenlik takibi kaydedilemedi ({type(exc).__name__})."
        self.refresh()

    @Slot(str)
    def unfollowSecurityUpdate(self, package: str) -> None:
        pkg = str(package or "").strip()
        if not pkg:
            return
        try:
            res = self._guardian.unfollow_security_update(pkg)
            self._status_message = str(res.get("summary_tr") or f"«{pkg}» güvenlik takibinden çıkarıldı.")
        except Exception as exc:
            self._status_message = f"Güvenlik takibi kaldırılamadı ({type(exc).__name__})."
        self.refresh()

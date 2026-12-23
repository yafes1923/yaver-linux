"""2026-12-21: Bölüm 5 (Muhafız sade UI), Bölüm 7 (Sohbet tek ilerleme göstergesi) ve
Bölüm 8 (Dinamik sohbet kartları) offscreen QQmlComponent/QQmlApplicationEngine testleri.

Doğrular:
- 7 QML dosyasının tamamı (HealthSecurityPage, ChatPanel, TaskProgressStrip, WeatherCard,
  ComparisonCard, VideoEmbedCard, ImageCard) obsidian, classic_blue ve sandstone temalarında
  hem geniş (1280px) hem dar (480px) genişlikte 0 hata / 0 uyarı ile yüklenir.
- ChatPanel.qml aktif görev sırasında yalnız TEK ilerleme göstergesi (TaskProgressStrip)
  gösterir, başlık durum etiketiyle çift gösterim yapmaz, teknik kriter/tur metinlerini
  sade doğal Türkçeye çevirir ve görev bitince tamamen gizlenir.
- HealthSecurityPage.qml eski 5 soruluk kutu duvarları yerine tek bakışlık sade kartlar
  (kısa ad, önem rozeti, etki özeti, "Ne yapmalısın?", tek ana düğme + Yaver ile incele,
  varsayılan kapalı "Teknik ayrıntılar ▾") sunar.
- WeatherCard, ComparisonCard, VideoEmbedCard ve ImageCard duyarlı (1280px / 480px) ve
  dürüst veri sınırlarıyla çalışır.
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import unittest

from tests.health_security_qml import PARTS

REPO_ROOT = Path(__file__).resolve().parents[1]
UI_DIR = REPO_ROOT / "src" / "yaver_linux" / "ui"


class UiPolishAndSingleProgressDec21Tests(unittest.TestCase):
    def test_all_seven_qml_files_and_behaviors_across_themes_and_widths(self) -> None:
        script = f"""
import os, sys
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["YAVER_DESKTOP_SIDE_EFFECTS"] = "0"

from pathlib import Path
from PySide6.QtCore import QAbstractListModel, QModelIndex, QObject, Property, Qt, QUrl, Signal, Slot, qInstallMessageHandler
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent, QQmlEngine
from PySide6.QtQuick import QQuickItem, QQuickWindow

warnings = []
def handler(mode, ctx, msg):
    text = str(msg or "")
    if any(k in text for k in (
        "ReferenceError", "TypeError", "Error", "Unable to assign",
        "Cannot assign", "Binding loop", "Cannot read property", "Cannot read properties"
    )):
        warnings.append(text)
qInstallMessageHandler(handler)

app = QGuiApplication(sys.argv)
ui_dir = Path({str(UI_DIR)!r})

# 0) Direct QQmlComponent compile check for all 7 modified QML files
comp_engine = QQmlEngine()
comp_engine.addImportPath(str(ui_dir))
for name in (
    *{PARTS!r},
    "ChatPanel.qml",
    "TaskProgressStrip.qml",
    "WeatherCard.qml",
    "ComparisonCard.qml",
    "VideoEmbedCard.qml",
    "ImageCard.qml",
):
    comp = QQmlComponent(comp_engine, QUrl.fromLocalFile(str(ui_dir / name)))
    assert comp.status() == QQmlComponent.Status.Ready, f"{{name}} compile failed: {{comp.errorString()}}"


class StubChatModel(QAbstractListModel):
    def __init__(self, rows=None):
        super().__init__()
        self._rows = list(rows or [])

    def roleNames(self):
        return {{Qt.ItemDataRole.UserRole + 1: b"modelData"}}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or not (0 <= index.row() < len(self._rows)):
            return None
        return self._rows[index.row()]

    def set_rows(self, rows):
        self.beginResetModel()
        self._rows = list(rows)
        self.endResetModel()


class StubObj(QObject):
    changed = Signal()
    ready = Signal(str, "QVariant")
    def __init__(self):
        super().__init__()
    @Property(bool, notify=changed)
    def busy(self): return False
    @Property(str, notify=changed)
    def status(self): return ""
    @Property(bool, notify=changed)
    def readyProp(self): return True
    @Property("QVariantList", notify=changed)
    def conversations(self): return []
    @Property(str, notify=changed)
    def transcript(self): return ""
    @Property(bool, notify=changed)
    def active(self): return False
    @Property(bool, notify=changed)
    def continuous(self): return False
    @Property(str, notify=changed)
    def state(self): return "idle"
    @Property(str, notify=changed)
    def lastError(self): return ""
    @Property(int, notify=changed)
    def pendingCount(self): return 0
    @Property(int, notify=changed)
    def conversationCount(self): return 0
    @Property("QVariantList", notify=changed)
    def pendingItems(self): return []
    @Property(bool, notify=changed)
    def processing(self): return False
    @Property(bool, notify=changed)
    def externalConsent(self): return False
    @Slot(str)
    def searchHistory(self, q): pass
    @Slot(int)
    def historyPage(self, d): pass
    @Slot()
    def dismissError(self): pass
    @Slot(str, str, result="QVariant")
    def resolve(self, url, req_id=""): return {{}}


class StubMemory(QObject):
    changed = Signal()
    @Property(bool, notify=changed)
    def ready(self): return True
    @Property(bool, notify=changed)
    def busy(self): return False
    @Property(str, notify=changed)
    def status(self): return ""
    @Property("QVariantList", notify=changed)
    def conversations(self): return []
    @Slot(str)
    def searchHistory(self, q): pass
    @Slot(int)
    def historyPage(self, d): pass


class StubPackages(QObject):
    changed = Signal()
    @Property(bool, notify=changed)
    def active(self): return False
    @Property(bool, notify=changed)
    def busy(self): return False
    @Property(bool, notify=changed)
    def canApprove(self): return False
    @Property(bool, notify=changed)
    def backupFailed(self): return False
    @Property(str, notify=changed)
    def backupStatus(self): return ""
    @Property(str, notify=changed)
    def state(self): return ""
    @Property(str, notify=changed)
    def output(self): return ""
    @Property(str, notify=changed)
    def reviewDigest(self): return ""
    @Property(int, notify=changed)
    def percent(self): return 0
    @Property("QVariantMap", notify=changed)
    def review(self): return {{}}
    @Property("QVariantMap", notify=changed)
    def meta(self): return {{}}


class StubActions(QObject):
    changed = Signal()
    @Property(bool, notify=changed)
    def active(self): return False
    @Property(bool, notify=changed)
    def busy(self): return False
    @Property(bool, notify=changed)
    def canExecute(self): return False
    @Property(bool, notify=changed)
    def desktopAllowed(self): return False
    @Property(str, notify=changed)
    def status(self): return ""
    @Property(str, notify=changed)
    def choiceKind(self): return ""
    @Property("QVariantMap", notify=changed)
    def preview(self): return {{}}
    @Property("QVariantList", notify=changed)
    def applicationChoices(self): return []


class StubDesktopTasks(QObject):
    changed = Signal()
    @Property(bool, notify=changed)
    def active(self): return False
    @Property(bool, notify=changed)
    def canStart(self): return False
    @Property(bool, notify=changed)
    def requestedReview(self): return False
    @Property(str, notify=changed)
    def state(self): return ""
    @Property(str, notify=changed)
    def status(self): return ""
    @Property("QVariantMap", notify=changed)
    def plan(self): return {{}}
    @Property("QVariantMap", notify=changed)
    def review(self): return {{}}
    @Property("QVariantList", notify=changed)
    def choices(self): return []
    @Property("QVariantList", notify=changed)
    def steps(self): return []


class StubAgent(QObject):
    changed = Signal()
    @Property(bool, notify=changed)
    def active(self): return False
    @Property(bool, notify=changed)
    def busy(self): return False
    @Property(bool, notify=changed)
    def canApprove(self): return False
    @Property(str, notify=changed)
    def displayState(self): return ""
    @Property(str, notify=changed)
    def status(self): return ""
    @Property(float, notify=changed)
    def progress(self): return 0.0
    @Property("QVariantMap", notify=changed)
    def plan(self): return {{}}
    @Property("QVariantList", notify=changed)
    def steps(self): return []


class StubAutomation(QObject):
    guardianChanged = Signal()
    busyChanged = Signal()
    statusChanged = Signal()
    @Property(bool, notify=busyChanged)
    def busy(self): return False
    @Property(str, notify=statusChanged)
    def statusMessage(self): return ""
    @Property(bool, notify=guardianChanged)
    def guardianEnabled(self): return True
    @Property(bool, notify=guardianChanged)
    def guardianRealtimeEnabled(self): return True
    @Property(bool, notify=guardianChanged)
    def guardianAntivirusRealtimeEnabled(self): return True
    @Property(bool, notify=guardianChanged)
    def guardianSpokenCritical(self): return False
    @Property(bool, notify=guardianChanged)
    def guardianSecurityUpdating(self): return False
    @Property(bool, notify=guardianChanged)
    def guardianAccessBusy(self): return False
    @Property("QVariantMap", notify=guardianChanged)
    def guardianFeedState(self): return {{"last_security_update_tr": "21.12.2026 04:00", "history": []}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianSecurityUpdateProgress(self): return {{"status": "idle", "running": False}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianEnginesStatus(self): return {{"active_engines_tr": "Yerleşik Muhafız"}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianDaemonStatus(self): return {{"active": True, "enabled": True, "label_tr": "Etkin"}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianRealtimeStatus(self): return {{"active": True}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianLastFileScan(self): return {{}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianScanProgress(self): return {{"running": False}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianThresholds(self): return {{"cpu_temp_warn_c": 85, "gpu_edge_warn_c": 85, "disk_used_pct_warn": 85, "ram_avail_pct_warn": 12}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianQuickScanSchedule(self): return {{"enabled": True, "frequency": "daily", "hour": 13}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianFullScanSchedule(self): return {{"enabled": True, "frequency": "weekly", "weekday": 6, "hour": 21}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianDeferredScanStatus(self): return {{}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianAccessMonitor(self): return {{"installed": False, "label_tr": ""}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianSecurityInvestigation(self): return {{}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianLastRemediation(self): return {{}}
    @Property("QVariantList", notify=guardianChanged)
    def guardianRuleMetrics(self): return []
    @Property("QVariantList", notify=guardianChanged)
    def guardianCustomRules(self): return []
    @Property("QVariantList", notify=guardianChanged)
    def guardianPermissions(self): return []
    @Property("QVariantList", notify=guardianChanged)
    def guardianQuarantineItems(self): return []
    @Property("QVariantList", notify=guardianChanged)
    def guardianHistory(self): return []
    @Property("QVariantList", notify=guardianChanged)
    def guardianIssuesAcknowledged(self): return []
    @Property("QVariantList", notify=guardianChanged)
    def guardianIssuesResolved(self): return []
    @Property("QVariantList", notify=guardianChanged)
    def guardianIssuesActive(self):
        return [
            {{
                "key": "orjson-1",
                "domain": "security",
                "rule_id": "python_deps",
                "status": "active",
                "status_tr": "Aktif",
                "severity": "medium",
                "severity_tier": "attention",
                "short_title": "orjson — Python güvenlik açığı",
                "affects_summary_tr": "Yalnızca python-orjson paketini etkiler; diğer 78 Python paketinde bilinen açık yok.",
                "what_to_do_tr": "Resmi paket güncellemesini bekleyin, pip ile üzerine yazmayın.",
                "primary_action_label_tr": "Güncellemeyi takip et",
                "can_investigate_jarvis": True,
                "first_seen_tr": "21.12.2026 04:00",
                "last_seen_tr": "21.12.2026 04:00",
                "occurrences": 1,
                "technical_details": {{"package": "python-orjson", "identifiers": ["PYSEC-2026-1"]}},
            }}
        ]
    @Property("QVariantMap", notify=guardianChanged)
    def guardianExtendedCoverage(self): return {{"available": True, "categories": []}}
    @Property("QVariantList", notify=guardianChanged)
    def guardianSixBlocks(self):
        return [
            {{"id": "malware_status", "title_tr": "Zararlı Yazılım Durumu", "tier": "clean", "count": 0, "headline_tr": "Bilinen tehdit bulunamadı", "detail_tr": "", "items_preview": []}},
            {{"id": "verified_vulnerabilities", "title_tr": "Doğrulanmış Açıklar", "tier": "attention", "count": 1, "headline_tr": "1 Python açığı", "detail_tr": "", "items_preview": []}},
            {{"id": "needs_review", "title_tr": "İncelenmesi Gereken Kayıtlar", "tier": "attention", "count": 1, "headline_tr": "1 yedek çekirdek", "detail_tr": "", "items_preview": []}},
            {{"id": "unverified_packages", "title_tr": "Doğrulanamayan Paketler", "tier": "unverified", "count": 12, "headline_tr": "12 özel paket doğrulanamadı", "detail_tr": "", "items_preview": []}},
            {{"id": "pending_security_updates", "title_tr": "Bekleyen Güvenlik Güncellemeleri", "tier": "clean", "count": 0, "headline_tr": "Bekleyen güncelleme yok", "detail_tr": "", "items_preview": []}},
            {{"id": "recommended_safe_actions", "title_tr": "Önerilen Güvenli İşlemler", "tier": "clean", "count": 1, "headline_tr": "Akıllı Tarama hazır", "detail_tr": "", "items_preview": []}},
        ]
    @Property("QVariantMap", notify=guardianChanged)
    def guardianDashboardSummary(self):
        return {{"overall_tier": "attention", "overall_label_tr": "İncelenmesi gereken kayıt var", "running_kernel": {{"package": "linux-cachyos", "release": "6.12"}}, "blocks": self.guardianSixBlocks}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianReportManifest(self): return {{"hint_tr": ""}}
    @Property("QVariantMap", notify=guardianChanged)
    def guardianLastScan(self):
        return {{"scanned_at": "2026-12-21T04:00:00Z", "scanned_at_tr": "21.12.2026 04:00", "health": {{"state": "ok"}}, "security": {{"state": "attention"}}, "coverage": [], "dashboard_summary": self.guardianDashboardSummary, "security_cards": []}}
    @Slot(bool)
    def setSecurityPageActive(self, v): pass
    @Slot(bool)
    def setHealthPageActive(self, v): pass
    @Slot(str)
    def investigateGuardianBlockWithYaver(self, b): pass
    @Slot()
    def investigateGuardianOverviewWithYaver(self): pass
    @Slot(str)
    def investigateGuardianIssueWithYaver(self, k): pass
    @Slot(str)
    def investigateGuardianCardWithYaver(self, c): pass


class StubBackend(QObject):
    changed = Signal()
    themeNameChanged = Signal()
    activeVideoIdChanged = Signal()

    def __init__(self):
        super().__init__()
        self._theme = "obsidian"
        self._busy = True
        self._active_video = ""
        self._chat_model = StubChatModel([])
        self._memory = StubMemory()
        self._network = StubObj()
        self._voice = StubObj()
        self._attachments = StubObj()
        self._images = StubObj()
        self._packages = StubPackages()
        self._actions = StubActions()
        self._desktop_tasks = StubDesktopTasks()
        self._agent = StubAgent()
        self._automation = StubAutomation()

    @Property(str, notify=themeNameChanged)
    def themeName(self): return self._theme
    def set_theme(self, t):
        self._theme = t
        self.themeNameChanged.emit()
    @Property(bool, constant=True)
    def reducedMotion(self): return True
    @Property(bool, notify=changed)
    def busy(self): return self._busy
    def set_busy(self, v):
        self._busy = bool(v)
        self.changed.emit()
    @Property(str, notify=changed)
    def errorMessage(self): return ""
    @Property(str, notify=changed)
    def authRequiredMessage(self): return ""
    @Property(str, notify=changed)
    def authRequiredButtonLabel(self): return ""
    @Property(bool, notify=changed)
    def visionOfferPending(self): return False
    @Property(str, notify=changed)
    def quotaFallbackOffer(self): return ""
    @Property(bool, notify=changed)
    def screenNeedsMonitorChoice(self): return False
    @Property(bool, notify=changed)
    def canRedirectTurn(self): return False
    @Property(bool, notify=changed)
    def hasPendingApproval(self): return False
    @Property("QVariantMap", notify=changed)
    def pendingApproval(self): return {{}}
    @Property("QVariantMap", notify=changed)
    def pendingTaskAction(self): return {{}}
    @Property("QVariantMap", notify=changed)
    def pendingPackageReview(self): return {{}}
    @Property("QVariantList", notify=changed)
    def messages(self): return self._chat_model._rows
    @Property(QObject, constant=True)
    def chatModel(self): return self._chat_model
    @Property(QObject, constant=True)
    def memory(self): return self._memory
    @Property(QObject, constant=True)
    def network(self): return self._network
    @Property(QObject, constant=True)
    def voice(self): return self._voice
    @Property(QObject, constant=True)
    def attachments(self): return self._attachments
    @Property(QObject, constant=True)
    def images(self): return self._images
    @Property(QObject, constant=True)
    def packages(self): return self._packages
    @Property(QObject, constant=True)
    def actions(self): return self._actions
    @Property(QObject, constant=True)
    def desktopTasks(self): return self._desktop_tasks
    @Property(QObject, constant=True)
    def agent(self): return self._agent
    @Property(QObject, constant=True)
    def automation(self): return self._automation
    @Property("QVariantMap", constant=True)
    def metrics(self): return {{"cpu": 12, "ram": 35, "cpuTemp": 48, "disk": 50, "gpu": {{"usage": 8}}}}
    @Property(str, notify=activeVideoIdChanged)
    def activeVideoId(self): return self._active_video
    @Slot(str)
    def setActiveVideoId(self, v):
        self._active_video = str(v or "")
        self.activeVideoIdChanged.emit()
    @Slot(str, result=str)
    def displayMessageTime(self, t): return str(t or "")
    @Slot(str, result=str)
    def displaySourceTime(self, t): return str(t or "")
    @Slot("QVariant", result="QVariantList")
    def messageSources(self, m): return []
    @Slot(str, bool, bool, result="QVariant")
    def richMessageBlocks(self, text, show_sources=True, streaming=False):
        return [{{"type": "markdown", "code": False, "text": str(text or "")}}] if text else []
    @Slot(str, bool, "QVariant", bool, result=str)
    def messageHtml(self, text, show_sources=False, verified_sources=None, explicit_links=False):
        return str(text or "")
    @Slot(str, str, result=str)
    def highlightCodeHtml(self, code, lang=""): return str(code or "")
    @Slot(str)
    def openSource(self, u): pass
    @Slot()
    def cancelCurrentResponse(self): pass
    @Slot()
    def cancelResponse(self): pass
    @Slot(str, result=bool)
    def sendMessage(self, t): return True
    @Slot(str)
    def resumeTaskCheckpoint(self, cid): pass
    @Slot(str)
    def cancelTaskCheckpoint(self, cid): pass


def walk_items(item):
    out = []
    if item is None:
        return out
    out.append(item)
    if hasattr(item, "childItems"):
        for c in item.childItems():
            out.extend(walk_items(c))
    return out


def find_all(root_obj, name):
    out = []
    seen = set()
    queue = []
    if hasattr(root_obj, "contentItem") and root_obj.contentItem() is not None:
        queue.append(root_obj.contentItem())
    else:
        queue.append(root_obj)
    queue.extend(root_obj.findChildren(QObject))
    idx = 0
    while idx < len(queue):
        n = queue[idx]
        idx += 1
        if n is None or id(n) in seen:
            continue
        seen.add(id(n))
        if hasattr(n, "objectName") and n.objectName() == name:
            out.append(n)
        if hasattr(n, "childItems"):
            queue.extend(n.childItems())
        if hasattr(n, "property"):
            ci = n.property("contentItem")
            if ci is not None and id(ci) not in seen:
                queue.append(ci)
    return out


def is_vis(item):
    if hasattr(item, "isVisible"):
        return bool(item.isVisible())
    return bool(item.property("visible"))


backend = StubBackend()

# 1) Test all 7 components across all 3 themes x 2 widths (1280px & 480px)
for theme_name in ("obsidian", "classic_blue", "sandstone"):
    backend.set_theme(theme_name)
    for width_px in (1280, 480):
        # 1a) ChatPanel single-progress behavior
        backend.set_busy(True)
        backend._chat_model.set_rows([
            {{
                "role": "assistant",
                "text": "Araştırma yapılıyor…",
                "time": "04:15",
                "status": "Yanıtlanıyor",
                "progressText": "1 eksik kriter tamamlanıyor · 1/3...",
                "progressPhase": "tur 1/3",
                "planSteps": [],
                "elapsedSeconds": -1,
                "sources": [],
                "images": [],
                "files": [],
            }}
        ])
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("backend", backend)
        engine.addImportPath(str(ui_dir))
        chat_host = '''
import QtQuick
import QtQuick.Controls
ApplicationWindow {{
    width: __WIDTH__; height: 760; visible: true
    ChatPanel {{ anchors.fill: parent }}
}}
'''.replace("__WIDTH__", str(width_px))
        engine.loadData(chat_host.encode("utf-8"), QUrl.fromLocalFile(str(ui_dir / "Dec21ChatHost.qml")))
        assert engine.rootObjects(), f"ChatPanel load failed ({{theme_name}}, {{width_px}}): {{warnings}}"
        win = engine.rootObjects()[0]
        for _ in range(8):
            app.processEvents()

        # Assert preserved objectNames and ZERO legacy toolProgressRow
        hist_list = find_all(win, "messageHistory")
        assert hist_list, f"messageHistory missing (warnings={{warnings}})"
        if hasattr(hist_list[0], "forceLayout"):
            hist_list[0].forceLayout()
            for _ in range(4):
                app.processEvents()
        assert not find_all(win, "toolProgressRow"), "Legacy toolProgressRow must be removed"
        all_strips = find_all(win, "taskProgressStrip")
        strips = [s for s in all_strips if is_vis(s)]
        assert len(strips) == 1, f"Expected exactly 1 visible TaskProgressStrip, got {{len(strips)}} / total {{len(all_strips)}} (count={{hist_list[0].property('count')}}, warnings={{warnings}}) ({{theme_name}}, {{width_px}})"

        # Header status label must not duplicate active TaskProgressStrip
        status_labels = [s for s in find_all(win, "messageStatusLabel") if is_vis(s)]
        assert len(status_labels) == 0, f"messageStatusLabel must hide while TaskProgressStrip is active"

        # Technical loop string sanitized to natural Turkish; no fake bar / no fake elapsed
        status_txts = [str(n.property("text") or "") for n in find_all(win, "taskProgressStatusText") if is_vis(n)]
        assert status_txts == ["Eksik adımlar tamamlanıyor…"], f"Unexpected sanitized text: {{status_txts}}"
        assert not any("1/3" in t or "kriter" in t.lower() for t in status_txts)
        bars = [b for b in find_all(win, "taskProgressBarTrack") if is_vis(b)]
        assert len(bars) == 0, "Progress bar must stay hidden without real plan steps"

        # When task finishes (status !== 'Yanıtlanıyor'), strip MUST hide completely even if stale progressText exists!
        backend.set_busy(False)
        backend._chat_model.set_rows([
            {{
                "role": "assistant",
                "text": "Görev tamamlandı.",
                "time": "04:16",
                "status": "",
                "progressText": "1 eksik kriter tamamlanıyor · 1/3...",
                "planSteps": [{{"title": "Adım 1", "status": "completed"}}],
                "taskSummary": {{"status": "partial", "status_label_tr": "Kısmen tamamlandı", "can_resume": True, "checkpoint_id": "cp-1", "completed_steps": ["Adım 1"], "remaining_steps": ["Adım 2"]}},
                "sources": [],
                "images": [],
                "files": [],
            }}
        ])
        for _ in range(8):
            app.processEvents()
        strips_after = [s for s in find_all(win, "taskProgressStrip") if is_vis(s)]
        assert len(strips_after) == 0, f"TaskProgressStrip must hide after completion, got {{len(strips_after)}}"
        assert find_all(win, "taskTransparencyCard"), "taskTransparencyCard hook missing"
        assert find_all(win, "resumeCheckpointButton"), "resumeCheckpointButton hook missing"
        assert find_all(win, "cancelCheckpointButton"), "cancelCheckpointButton hook missing"
        del engine

        # 1b) Dynamic chat cards (WeatherCard, ComparisonCard, VideoEmbedCard, ImageCard) + HealthSecurityPage
        cards_engine = QQmlApplicationEngine()
        cards_engine.rootContext().setContextProperty("backend", backend)
        cards_engine.addImportPath(str(ui_dir))
        cards_host = '''
import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
ApplicationWindow {{
    width: __WIDTH__; height: 900; visible: true
    ColumnLayout {{
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        WeatherCard {{
            id: wc
            Layout.fillWidth: true
            weatherData: ({{
                location: "İstanbul",
                provider: "Open-Meteo",
                updatedAt: "21.12.2026 04:15",
                current: {{ temp: "14°C", feelsLike: "12°C", condition: "Parçalı bulutlu", icon: "⛅", wind: "18 km/s", humidity: "%65" }},
                hourly: [{{ time: "05:00", icon: "⛅", temp: "13°C", precipProb: 15 }}, {{ time: "06:00", icon: "🌤️", temp: "14°C", precipProb: 10 }}],
                days: [{{ day: "Bugün", icon: "⛅", condition: "Parçalı bulutlu", tempMin: "9°C", tempMax: "16°C", precipProb: 20 }}]
            }})
        }}
        ComparisonCard {{
            id: cc
            Layout.fillWidth: true
            compareData: ({{
                title: "Üç Seçenek",
                verdict: "Seçenek A daha dengeli bir tercih sunar.",
                products: [
                    {{ name: "Seçenek A", isWinner: true, price: "10.000 ₺", rating: "8,9", pros: ["Hızlı"] }},
                    {{ name: "Seçenek B", price: "11.000 ₺", rating: "0" }},
                    {{ name: "Seçenek C", price: "9.500 ₺", rating: "—" }}
                ]
            }})
        }}
        VideoEmbedCard {{
            id: vc
            Layout.fillWidth: true
            videoData: ({{
                videoId: "vid_test_1",
                title: "KDE Plasma Wayland Rehberi",
                channel: "Linux Türkiye",
                duration: "12:34",
                lang: "tr",
                langLabel: "Türkçe",
                languageVerified: true,
                providerLabel: "YouTube",
                sourceUrl: "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                embedUrl: "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ?autoplay=0&rel=0",
                embedAllowed: true
            }})
        }}
        ImageCard {{
            id: ic
            Layout.fillWidth: true
            loadError: "Ağ zaman aşımı"
            imageData: ({{ title: "Test Görseli", image_url: "", source_url: "https://example.com" }})
        }}
    }}
}}
'''.replace("__WIDTH__", str(width_px))
        cards_engine.loadData(cards_host.encode("utf-8"), QUrl.fromLocalFile(str(ui_dir / "Dec21CardsHost.qml")))
        assert cards_engine.rootObjects(), f"Cards load failed ({{theme_name}}, {{width_px}}): {{warnings}}"
        cwin = cards_engine.rootObjects()[0]
        for _ in range(8):
            app.processEvents()

        # WeatherCard assertions
        wc = find_all(cwin, "weatherCard")[0]
        assert bool(wc.property("compact")) == (width_px < 520)
        assert find_all(cwin, "weatherTodayMinMax"), "WeatherCard today min/max missing"
        assert find_all(cwin, "weatherFooter"), "WeatherCard footer missing"
        assert find_all(cwin, "weatherHourlySection"), "WeatherCard hourly strip missing"

        # ComparisonCard assertions: 3 cols on 1280px, 1 col on 480px; no fabricated rating badges
        cc = find_all(cwin, "comparisonCard")[0]
        expected_cols = 3 if width_px >= 760 else 1
        assert int(cc.property("gridCols")) == expected_cols, f"Expected {{expected_cols}} cols at {{width_px}}px, got {{cc.property('gridCols')}}"
        vis_ratings = [r for r in find_all(cwin, "comparisonRatingBadge") if is_vis(r)]
        assert len(vis_ratings) == 1, f"Only 1 real rating should show (not '0' or '—'), got {{len(vis_ratings)}}"
        assert find_all(cwin, "comparisonVerdict"), "ComparisonCard verdict missing"

        # VideoEmbedCard assertions: strict 16:9 ratio, closed loader, cover play button
        stage = find_all(cwin, "videoStage")[0]
        sw = float(stage.property("width") or stage.property("stageWidth"))
        sh = float(stage.property("height") or stage.property("implicitHeight"))
        expected_h = max(160, min(380, round(sw * 9 / 16)))
        assert abs(sh - expected_h) <= 2, f"Video stage not 16:9: {{sw}}x{{sh}} vs expected {{expected_h}}"
        loader = find_all(cwin, "videoWebEngineLoader")[0]
        assert not bool(loader.property("active")), "Video Loader must stay inactive before user clicks Play"
        assert find_all(cwin, "videoCoverPlayButton"), "Center play button missing"

        # ImageCard error placeholder assertions: compact 72px height, no freeze
        ic = find_all(cwin, "imageCard")[0]
        assert int(ic.property("pictureBoxHeight")) == 72, f"Expected compact 72px error placeholder, got {{ic.property('pictureBoxHeight')}}"
        del cards_engine

        # 1c) HealthSecurityPage assertions across all 3 themes & both widths
        hs_engine = QQmlApplicationEngine()
        hs_engine.rootContext().setContextProperty("backend", backend)
        hs_engine.addImportPath(str(ui_dir))
        hs_host = '''
import QtQuick
import QtQuick.Controls
ApplicationWindow {{
    width: __WIDTH__; height: 840; visible: true
    HealthSecurityPage {{
        id: hsPage
        objectName: "hsRoot"
        anchors.fill: parent
        scope: "security"
    }}
}}
'''.replace("__WIDTH__", str(width_px))
        hs_engine.loadData(hs_host.encode("utf-8"), QUrl.fromLocalFile(str(ui_dir / "Dec21HsHost.qml")))
        assert hs_engine.rootObjects(), f"HealthSecurityPage load failed ({{theme_name}}, {{width_px}}): {{warnings}}"
        hwin = hs_engine.rootObjects()[0]
        for _ in range(8):
            app.processEvents()
        hs_root = find_all(hwin, "hsRoot")[0]
        hs_root.setProperty("tab", 2)
        for _ in range(6):
            app.processEvents()
        assert find_all(hwin, "issueShortTitle_orjson-1"), "Short title missing on clean IssueCard"
        assert find_all(hwin, "primaryActionIssue_orjson-1"), "Primary action button missing on clean IssueCard"
        assert find_all(hwin, "investigateIssue_orjson-1"), "Yaver ile incele button missing"
        assert find_all(hwin, "techDetailsIssue_orjson-1"), "Teknik ayrıntılar toggle missing"
        del hs_engine

assert not warnings, f"QML runtime warnings: {{warnings}}"
print("DEC21_UI_POLISH_OK")
"""
        env = dict(os.environ)
        env["PYTHONPATH"] = str(REPO_ROOT / "src")
        r = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60, env=env, check=False)
        self.assertEqual(r.returncode, 0, f"STDOUT:\n{r.stdout}\nSTDERR:\n{r.stderr}")
        self.assertIn("DEC21_UI_POLISH_OK", r.stdout)


if __name__ == "__main__":
    unittest.main()

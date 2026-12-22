"""Offscreen QML verification for Checkpoint 3:
- Section 5: LearningCenterPage.qml (3 main tabs + Advanced Details + single toggle + 6 skill groups)
- Section 7: SettingsPage.qml (independent Learning & Performance tab at index 8 + openCategoryByKey + 14 controls)
"""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import unittest

PROJECT = Path(__file__).resolve().parents[1]

_QML_VERIFY_SCRIPT = r'''
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import Property, QObject, QUrl, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlComponent
from PySide6.QtQuick import QQuickItem, QQuickWindow
from PySide6.QtTest import QTest
from shiboken6 import isValid

from yaver_linux.controller import Controller
from yaver_linux.learning.qt_bridge import LearningCenterBridge
from yaver_linux.learning.store import LearningStore


def walk(item):
    if item is None or not isValid(item):
        return
    yield item
    if hasattr(item, "childItems"):
        for ch in item.childItems():
            yield from walk(ch)


def find_all(root, name):
    return [n for n in walk(root) if n.objectName() == name]


def find_one(root, name):
    hits = find_all(root, name)
    assert len(hits) == 1, f"Expected exactly 1 item named {name!r}, found {len(hits)}"
    return hits[0]


class FakeLearningContract(QObject):
    """Implements the full Section 5 & 7 backend contract for isolated UI verification."""

    changed = Signal()
    statusMessageChanged = Signal()
    researchProgressChanged = Signal()

    def __init__(self):
        super().__init__()
        self.calls = []
        self._state = "auto_paused"
        self._state_label = "Otomatik duraklatıldı"
        self._pause_reason = "Oyun modu etkin olduğu için öğrenme geçici olarak duraklatıldı."
        self._auto_enabled = True
        self._manual_paused = False
        self._lesson_filter = "all"
        self._skill_search = ""
        self._status_msg = ""
        self._status_tone = "success"
        self._prefs = {
            "autoEnabled": True,
            "manualPaused": False,
            "pauseInGames": True,
            "pauseOnHighRam": True,
            "pauseOnHighCpu": True,
            "autoMergeDuplicates": True,
            "autoEvaluateLowSuccess": True,
            "autoCleanUnused": True,
            "autoPermanentDelete": False,
            "archiveRetentionDays": 30,
            "unusedEvalDays": 90,
        }
        self._lessons = [
            {
                "id": "les_core",
                "title_tr": "Temel güvenlik kuralı",
                "display_title_tr": "Temel güvenlik kuralı",
                "status": "active",
                "protection_tier": "core",
                "protection_label_tr": "Zorunlu temel",
                "can_permanently_delete": False,
                "pinned": True,
                "protected": True,
                "what_learned_tr": "Parola alanlarına otomatik yazma yapılmaz.",
                "benefit_tr": "Güvenlik sınırını korur.",
                "when_used_tr": "Her masaüstü etkileşiminde.",
                "usefulness_tr": "12 kez başarıyla uygulandı.",
                "last_used_tr": "Bugün 10:15",
                "updated_tr": "Bugün 10:15",
                "confidence_pct": 100,
                "decay_pct": 100,
                "provider_tr": "Yerel",
                "usage_tasks": [],
                "technical_details_tr": "core=true",
            },
            {
                "id": "les_pinned",
                "title_tr": "Dolphin kısayol tercihi",
                "display_title_tr": "Dolphin kısayol tercihi",
                "status": "active",
                "protection_tier": "pinned",
                "protection_label_tr": "Sabitli",
                "pinned": True,
                "protected": False,
                "what_learned_tr": "Dosya aramada Ctrl+F kullan.",
                "benefit_tr": "Daha hızlı dosya bulma.",
                "when_used_tr": "Dolphin açıkken.",
                "usefulness_tr": "5 başarılı görev",
                "last_used_tr": "Dün",
                "updated_tr": "Dün",
                "confidence_pct": 92,
                "decay_pct": 98,
                "provider_tr": "Codex",
                "usage_tasks": [
                    {"goal_tr": "PDF bul", "outcome_tr": "Başarılı", "duration_tr": "1.2 sn", "tokens_tr": "420 token", "created_tr": "Dün"}
                ],
                "technical_details_tr": "id=les_pinned",
            },
            {
                "id": "les_clean",
                "title_tr": "Hava durumu özet tercihi",
                "display_title_tr": "Hava durumu özet tercihi",
                "status": "active",
                "protection_tier": "cleanable",
                "protection_label_tr": "Temizlenebilir",
                "pinned": False,
                "protected": False,
                "what_learned_tr": "Rüzgâr hızını km/sa olarak ver.",
                "benefit_tr": "Okunması kolay Türkçe çıktı sağlar.",
                "when_used_tr": "Hava durumu sorularında.",
                "usefulness_tr": "3 kez faydalı oldu.",
                "last_used_tr": "2 gün önce",
                "updated_tr": "2 gün önce",
                "confidence_pct": 84,
                "decay_pct": 90,
                "provider_tr": "Gemini ACP",
                "usage_tasks": [],
                "technical_details_tr": "id=les_clean",
            },
        ]
        self._skills_by_cat = [
            {
                "category_key": "core_system",
                "category_label_tr": "Temel sistem becerileri",
                "items": [
                    {
                        "id": "sys_pkg",
                        "name": "Paket bilgisi sorgulama",
                        "plain_summary_tr": "Kurulu paketleri ve sürümlerini okur.",
                        "example_command_tr": "Sistemimde Firefox kurulu mu?",
                        "protection_tier": "core",
                        "protection_label_tr": "Zorunlu temel",
                        "enabled": True,
                        "can_delete": False,
                    }
                ],
            },
            {
                "category_key": "desktop_browser",
                "category_label_tr": "Masaüstü ve tarayıcı",
                "items": [
                    {
                        "id": "desk_win",
                        "name": "Pencere düzenleme",
                        "plain_summary_tr": "Açık pencereleri düzenli konumlandırır.",
                        "example_command_tr": "Açık pencereleri listele",
                        "protection_tier": "protected",
                        "protection_label_tr": "Korunan",
                        "enabled": True,
                        "can_delete": False,
                    }
                ],
            },
            {
                "category_key": "research_news",
                "category_label_tr": "Araştırma ve haberler",
                "items": [],
            },
            {
                "category_key": "files_documents",
                "category_label_tr": "Dosya ve belge işlemleri",
                "items": [],
            },
            {
                "category_key": "system_security",
                "category_label_tr": "Sistem ve güvenlik",
                "items": [],
            },
            {
                "category_key": "personal_skills",
                "category_label_tr": "Kişisel beceriler",
                "items": [
                    {
                        "id": "my_custom_skill",
                        "name": "Proje notlarını özetle",
                        "plain_summary_tr": "Belirlenen klasördeki toplantı notlarını özetler.",
                        "example_command_tr": "Bu haftaki toplantı notlarını özetle",
                        "protection_tier": "personal",
                        "protection_label_tr": "Kişisel",
                        "enabled": True,
                        "can_delete": True,
                    }
                ],
            },
        ]

    @Property(str, notify=changed)
    def learningState(self): return self._state

    @Property(str, notify=changed)
    def learningStateLabelTr(self): return self._state_label

    @Property(str, notify=changed)
    def learningPauseReasonTr(self): return self._pause_reason

    @Property(bool, notify=changed)
    def learningAutoEnabled(self): return self._auto_enabled

    @Property(bool, notify=changed)
    def learningManualPaused(self): return self._manual_paused

    @Property("QVariantMap", notify=changed)
    def learningResourcePrefs(self): return dict(self._prefs)

    @Property("QVariantMap", notify=changed)
    def learningTrendSummary(self):
        return {
            "last7d": "4 yeni faydalı yöntem · 1 eski kayıt arşivlendi",
            "last30d": "11 doğrulanmış yöntem · 0 güvenlik ihlali",
            "usefulCount": 11,
            "reviewNeededCount": 2,
            "recentHighlights": [
                {"what_learned_tr": "Dolphin'de hızlı arama kısayolu", "how_used_tr": "Dosya bulma görevlerinde öncelikli kullanılır."}
            ],
        }

    @Property("QVariantList", notify=changed)
    def skillsByCategory(self): return list(self._skills_by_cat)

    @Property("QVariantMap", notify=changed)
    def settings(self): return {"enabled": self._auto_enabled, "observe_only": False, "self_improvement_research": False, "research_frequency": "weekly"}

    @Property("QVariantMap", notify=changed)
    def counts(self):
        return {
            "lessons_active": 3, "lessons_candidate": 0, "lessons_stale": 0, "lessons_quarantined": 0,
            "skills_bundled_active": 2, "skills_active": 1, "skills_candidate": 0,
            "episodes": 2, "profiles_total": 1, "proposals_awaiting": 0, "review_badge": 2,
        }

    @Property("QVariantMap", notify=changed)
    def impactMetrics(self): return {"any_measured": False}

    @Property("QVariantMap", notify=changed)
    def measurableStats(self): return {"sufficient_data": False, "status_message_tr": "Yeterli eşdeğer A/B ölçümü henüz birikmedi."}

    @Property("QVariantList", notify=changed)
    def staleLessons(self): return []

    @Property("QVariantList", notify=changed)
    def comparisonRows(self): return []

    @Property("QVariantList", notify=changed)
    def episodes(self): return [{"id": "ep1", "goal_display_tr": "Örnek görev", "outcome_class": "first_attempt_success", "method_summary_tr": "Erişilebilirlik", "provider_tr": "Codex", "duration_tr": "1.1 sn", "created_tr": "Bugün", "technical_details_tr": "ok"}]

    @Property("QVariantList", notify=changed)
    def recentLessons(self): return []

    @Property("QVariantList", notify=changed)
    def lessons(self): return list(self._lessons)

    @Property("QVariantList", notify=changed)
    def skillsList(self): return []

    @Property("QVariantList", notify=changed)
    def bundledSkillsList(self): return []

    @Property("QVariantList", notify=changed)
    def learnedSkillsList(self): return []

    @Property("QVariantMap", notify=changed)
    def environmentSummary(self): return {"verified_on_current_os": True, "verification_badge_tr": "CachyOS · KDE Wayland doğrulandı"}

    @Property(str, notify=changed)
    def skillSearchQuery(self): return self._skill_search

    @Property("QVariantList", notify=changed)
    def desktopProfiles(self): return []

    @Property("QVariantList", notify=changed)
    def guardianProfiles(self):
        return [{
            "workload_mode": "gaming",
            "workload_label_tr": "Oyun",
            "metric_key": "cpu_temp_c",
            "metric_label_tr": "İşlemci sıcaklığı",
            "normal_summary_tr": "Yalnız bu profil duraklatıldı (genel öğrenme etkin)",
            "progress_tr": "Sapma nedeniyle bu profil izlemede",
            "drift_flagged": True,
            "ready": False,
            "sample_count": 20,
            "updated_tr": "Bugün",
            "technical_details_tr": "med=78.0",
        }]

    @Property("QVariantList", notify=changed)
    def proposalsList(self): return []

    @Property("QVariantList", notify=changed)
    def researchRuns(self): return []

    @Property("QVariantList", notify=changed)
    def researchGuardEvents(self): return []

    @Property("QVariantMap", notify=changed)
    def researchStatus(self): return {"current_state_tr": "Bekliyor", "next_run_tr": "Haftalık"}

    @Property("QVariantMap", notify=changed)
    def observationSummary(self): return {"status_tr": "Hazır"}

    @Property("QVariantMap", notify=researchProgressChanged)
    def researchProgress(self): return {"running": False}

    @Property(bool, notify=changed)
    def researchBusy(self): return False

    @Property(str, notify=statusMessageChanged)
    def statusMessage(self): return self._status_msg

    @Property(str, notify=statusMessageChanged)
    def statusTone(self): return self._status_tone

    @Property(str, notify=changed)
    def lessonFilter(self): return self._lesson_filter

    @Property("QVariantMap", notify=changed)
    def cleanupPreview(self): return {}

    @Property("QVariantMap", notify=changed)
    def maintenanceSummary(self): return {"capacity": {"active_lessons": 3, "active_lessons_target": 200}, "lastRun": {"summaryTr": "Son bakım başarılı."}}

    @Slot()
    def refresh(self): self.calls.append(("refresh",))

    @Slot(bool)
    def setShown(self, shown): self.calls.append(("setShown", shown))

    @Slot()
    def refreshFromUser(self): self.calls.append(("refreshFromUser",))

    @Slot(bool)
    def setLearningAutoEnabled(self, val):
        self._auto_enabled = bool(val)
        self._prefs["autoEnabled"] = bool(val)
        self.calls.append(("setLearningAutoEnabled", bool(val)))
        self.changed.emit()

    @Slot(str)
    def pauseLearningManually(self, reason):
        self._manual_paused = True
        self._state = "manually_paused"
        self._prefs["manualPaused"] = True
        self.calls.append(("pauseLearningManually", str(reason)))
        self.changed.emit()

    @Slot()
    def resumeLearningManually(self):
        self._manual_paused = False
        self._state = "active"
        self._prefs["manualPaused"] = False
        self.calls.append(("resumeLearningManually",))
        self.changed.emit()

    @Slot(str, "QVariant")
    def updateLearningPerfSetting(self, key, val):
        self._prefs[str(key)] = val
        self.calls.append(("updateLearningPerfSetting", str(key), val))
        self.changed.emit()

    @Slot(str, bool)
    def protectLesson(self, lesson_id, val):
        self.calls.append(("protectLesson", str(lesson_id), bool(val)))

    @Slot(str, bool)
    def pinLesson(self, lesson_id, val):
        self.calls.append(("pinLesson", str(lesson_id), bool(val)))

    @Slot(str)
    def archiveLesson(self, lesson_id):
        self.calls.append(("archiveLesson", str(lesson_id)))

    @Slot(str)
    def permanentlyDeleteLesson(self, lesson_id):
        self.calls.append(("permanentlyDeleteLesson", str(lesson_id)))

    @Slot()
    def runMaintenanceNow(self):
        self.calls.append(("runMaintenanceNow",))

    @Slot()
    def undoLastMaintenance(self):
        self.calls.append(("undoLastMaintenance",))

    @Slot(str, str)
    def resetSingleGuardianProfile(self, wl, mk):
        self.calls.append(("resetSingleGuardianProfile", str(wl), str(mk)))

    @Slot(str)
    def setLessonFilter(self, filt):
        self._lesson_filter = str(filt)
        self.changed.emit()

    @Slot(str)
    def setSearchQuery(self, q): self.calls.append(("setSearchQuery", str(q)))

    @Slot(str)
    def setSkillSearchQuery(self, q):
        self._skill_search = str(q)
        self.changed.emit()

    @Slot(str, bool)
    def toggleLessonEnabled(self, lid, val): self.calls.append(("toggleLessonEnabled", str(lid), bool(val)))

    @Slot(str, str)
    def setLessonStatus(self, lid, st): self.calls.append(("setLessonStatus", str(lid), str(st)))

    @Slot(str)
    def reactivateLesson(self, lid): self.calls.append(("reactivateLesson", str(lid)))

    @Slot(str, bool)
    def setSkillEnabled(self, sid, val): self.calls.append(("setSkillEnabled", str(sid), bool(val)))

    @Slot(str)
    def deleteSkill(self, sid): self.calls.append(("deleteSkill", str(sid)))

    @Slot(str, bool)
    def setSettingBool(self, k, v): self.calls.append(("setSettingBool", str(k), bool(v)))

    @Slot(str, str)
    def setSettingStr(self, k, v): self.calls.append(("setSettingStr", str(k), str(v)))

    @Slot()
    def previewCleanup(self): pass

    @Slot()
    def applyCleanup(self): pass

    @Slot()
    def runResearchNow(self): pass


app = QGuiApplication(["yaver-cp3-ui-test"])
ui_dir = Path(sys.argv[1])

with tempfile.TemporaryDirectory(prefix="yaver-cp3-ui-") as tmp:
    d = Path(tmp)
    with patch.dict(os.environ, {"XDG_DATA_HOME": str(d / "data")}):
        controller = Controller(d, auto_connect=False)
        fake_lrn = FakeLearningContract()

        # 1) Load LearningCenterPage.qml with full contract mock (0 errors / 0 warnings)
        engine1 = QQmlApplicationEngine()
        warnings1 = []
        engine1.warnings.connect(lambda ws: warnings1.extend(str(w.toString()) for w in ws))
        engine1.rootContext().setContextProperty("backend", controller)
        engine1.rootContext().setContextProperty("learning", fake_lrn)

        win1 = QQuickWindow()
        win1.resize(680, 820)
        comp1 = QQmlComponent(engine1, QUrl.fromLocalFile(str(ui_dir / "LearningCenterPage.qml")))
        assert comp1.status() == QQmlComponent.Status.Ready, f"LearningCenterPage errors: {[e.toString() for e in comp1.errors()]}"
        lc = comp1.create()
        assert lc is not None
        lc.setParentItem(win1.contentItem())
        lc.setWidth(680)
        lc.setHeight(820)
        QTest.qWait(80)
        assert warnings1 == [], f"LearningCenterPage QML warnings: {warnings1}"

        # Check exactly 3 main tabs in learningMainTabs
        main_tabs = find_one(lc, "learningMainTabs")
        tab_names = [ch.objectName() for ch in main_tabs.childItems() if ch.objectName().startswith("tabLearning")]
        assert tab_names == ["tabLearningOverview", "tabLearningLessons", "tabLearningSkills"], f"Unexpected main tabs: {tab_names}"

        # Check Overview: status banner, single honest impact card (no duplicate measurableStatsCard), 7/30d trend, settings button
        assert find_one(lc, "learningHeroTitle").property("text") == "Otomatik duraklatıldı"
        assert "Oyun modu" in find_one(lc, "learningPauseReasonText").property("text")
        assert len(find_all(lc, "impactSectionCard")) == 1
        assert len(find_all(lc, "measurableStatsCard")) == 0, "Duplicate measurableStatsCard must be merged!"
        assert find_one(lc, "impactUnmeasuredNote").isVisible()
        assert find_one(lc, "learningTrendCard") is not None
        assert find_one(lc, "trendLast7dBox") is not None
        assert find_one(lc, "trendLast30dBox") is not None
        assert find_one(lc, "recentHighlightsCard") is not None

        # Verify signal on clicking "Öğrenme ve Performans Ayarları"
        opened_settings = []
        lc.openLearningPerfSettingsRequested.connect(lambda: opened_settings.append(True))
        find_one(lc, "openLearningPerfSettingsBtn").clicked.emit()
        QTest.qWait(30)
        assert opened_settings == [True], "openLearningPerfSettingsRequested signal did not fire"

        # Check Öğrendiklerim (Tab 1): single toggle (no lessonToggle_ PillSwitch), protection badges, disabled delete for core/pinned
        lc.setProperty("activeTab", 1)
        QTest.qWait(60)
        assert len(find_all(lc, "toggleLessonBtn_les_clean")) == 1
        assert len(find_all(lc, "lessonToggle_les_clean")) == 0, "Duplicate PillSwitch must be removed!"
        assert find_one(lc, "lessonProtectionBadge_les_core") is not None
        assert find_one(lc, "lessonProtectionBadge_les_pinned") is not None
        assert find_one(lc, "lessonProtectionBadge_les_clean") is not None
        assert not find_one(lc, "deleteLessonBtn_les_core").isEnabled()
        assert not find_one(lc, "deleteLessonBtn_les_pinned").isEnabled()
        assert find_one(lc, "deleteLessonBtn_les_clean").isEnabled()
        assert find_one(lc, "deleteBlockedReason_les_core").isVisible()
        assert find_one(lc, "deleteBlockedReason_les_pinned").isVisible()
        assert not find_one(lc, "deleteBlockedReason_les_clean").isVisible()

        # Verify QML -> Python slot invocation via defensive helper
        find_one(lc, "protectLessonBtn_les_clean").clicked.emit()
        find_one(lc, "pinLessonBtn_les_clean").clicked.emit()
        find_one(lc, "archiveLessonBtn_les_clean").clicked.emit()
        QTest.qWait(30)
        assert ("protectLesson", "les_clean", True) in fake_lrn.calls, fake_lrn.calls
        assert ("pinLesson", "les_clean", True) in fake_lrn.calls, fake_lrn.calls
        assert ("archiveLesson", "les_clean") in fake_lrn.calls, fake_lrn.calls

        # Check Beceriler (Tab 2): 6 category groups, no delete button on core/protected skills, visible on personal skill
        lc.setProperty("activeTab", 2)
        QTest.qWait(60)
        expected_cats = [
            "core_system", "desktop_browser", "research_news",
            "files_documents", "system_security", "personal_skills",
        ]
        for ck in expected_cats:
            assert find_one(lc, f"skillCategoryGroup_{ck}") is not None
        assert not find_one(lc, "deleteSkillBtn_sys_pkg").isVisible()
        assert not find_one(lc, "deleteSkillBtn_desk_win").isVisible()
        assert find_one(lc, "deleteSkillBtn_my_custom_skill").isVisible()

        # Check Gelişmiş ayrıntılar: Experiences, Profiles (with single guardian reset), Proposals & Research
        find_one(lc, "advancedDetailsToggleBtn").clicked.emit()
        QTest.qWait(50)
        assert lc.property("advancedDetailsOpen") is True
        assert find_one(lc, "tabLearningExperiences") is not None
        assert find_one(lc, "tabLearningProfiles") is not None
        assert find_one(lc, "tabLearningProposals") is not None
        lc.setProperty("advancedSubTab", 1)
        QTest.qWait(50)
        assert find_one(lc, "resetSingleGuardianProfileBtn_gaming_cpu_temp_c") is not None

        # Verify font sizes >= 11px across LearningCenterPage
        small_fonts = []
        for item in walk(lc):
            if item.metaObject().className().startswith("QQuickText"):
                ps = item.property("font").pixelSize()
                if ps > 0 and ps < 11:
                    small_fonts.append((item.objectName(), item.property("text"), ps))
        assert small_fonts == [], f"Found text smaller than 11px in LearningCenterPage: {small_fonts}"

        # 2) Also verify LearningCenterPage loads with REAL LearningCenterBridge (0 errors / 0 warnings)
        real_store = LearningStore(d / "real_learning.db")
        real_bridge = LearningCenterBridge(real_store)
        engine_real = QQmlApplicationEngine()
        warnings_real = []
        engine_real.warnings.connect(lambda ws: warnings_real.extend(str(w.toString()) for w in ws))
        engine_real.rootContext().setContextProperty("backend", controller)
        engine_real.rootContext().setContextProperty("learning", real_bridge)
        comp_real = QQmlComponent(engine_real, QUrl.fromLocalFile(str(ui_dir / "LearningCenterPage.qml")))
        assert comp_real.status() == QQmlComponent.Status.Ready, [e.toString() for e in comp_real.errors()]
        lc_real = comp_real.create()
        assert lc_real is not None
        QTest.qWait(60)
        assert warnings_real == [], f"Real bridge LearningCenterPage warnings: {warnings_real}"
        real_bridge.close()
        real_store.close()

        # 3) Load SettingsPage.qml (0 errors / 0 warnings) and verify index preservation + openCategoryByKey + 14 controls
        engine2 = QQmlApplicationEngine()
        warnings2 = []
        engine2.warnings.connect(lambda ws: warnings2.extend(str(w.toString()) for w in ws))
        engine2.rootContext().setContextProperty("backend", controller)
        engine2.rootContext().setContextProperty("learning", fake_lrn)

        win2 = QQuickWindow()
        win2.resize(960, 860)
        comp2 = QQmlComponent(engine2, QUrl.fromLocalFile(str(ui_dir / "SettingsPage.qml")))
        assert comp2.status() == QQmlComponent.Status.Ready, f"SettingsPage errors: {[e.toString() for e in comp2.errors()]}"
        sp = comp2.create()
        assert sp is not None
        sp.setParentItem(win2.contentItem())
        sp.setWidth(960)
        sp.setHeight(860)
        QTest.qWait(80)
        assert warnings2 == [], f"SettingsPage QML warnings: {warnings2}"

        cat_box = find_one(sp, "settingsCategory")
        assert cat_box.property("count") == 9, f"Expected 9 categories, got {cat_box.property('count')}"
        assert find_one(sp, "settingsCategory2").property("text") == "Sesli Asistan"
        assert find_one(sp, "settingsCategory6").property("text") == "Bileşen Güncellemeleri"
        assert find_one(sp, "settingsCategory7").property("text") == "Hakkında"
        assert find_one(sp, "settingsCategory8").property("text") == "Öğrenme ve Performans"

        # Lazy loader must be inactive before selecting index 8
        lp_loader = find_one(sp, "learningPerformanceSettingsLoader")
        assert lp_loader.property("active") is False

        # Test openCategoryByKey helper
        assert sp.openCategoryByKey("voice") is True
        assert sp.property("currentCategory") == 2
        assert sp.openCategoryByKey("learning_performance") is True
        assert sp.property("currentCategory") == 8
        QTest.qWait(80)
        assert lp_loader.property("active") is True
        assert warnings2 == [], f"SettingsPage QML warnings after opening index 8: {warnings2}"

        # Policy note verification
        policy_txt = find_one(sp, "learningPerfPolicyNote").property("text")
        assert "Öğrenmeyi kapatmak mevcut becerilerin kullanımını ve gerçek zamanlı Muhafız güvenliğini etkilemez." in policy_txt

        # Verify all 14 controls exist
        controls_14 = [
            "perfAutoLearningSwitch",
            "perfPauseLearningBtn",
            "perfResumeLearningBtn",
            "perfPauseInGamesSwitch",
            "perfPauseHighRamSwitch",
            "perfPauseHighCpuSwitch",
            "perfAutoMergeDuplicatesSwitch",
            "perfAutoEvalLowSuccessSwitch",
            "perfAutoCleanUnusedSwitch",
            "perfAutoPermDeleteSwitch",
            "perfArchiveRetentionSlider",
            "perfUnusedEvalDaysSlider",
            "perfRunMaintenanceNowBtn",
            "perfUndoLastMaintenanceBtn",
        ]
        for cname in controls_14:
            assert find_one(sp, cname) is not None, f"Missing control: {cname}"

        # Verify MemAvailable note & default slider ranges
        mem_note = find_one(sp, "perfMemAvailableNote").property("text")
        assert "Kullanılabilir bellek" in mem_note and "disk önbelleği bellek baskısı sayılmaz" in mem_note, mem_note
        arch_slider = find_one(sp, "perfArchiveRetentionSlider")
        assert arch_slider.property("from") == 7 and arch_slider.property("to") == 90 and arch_slider.property("value") == 30
        unused_slider = find_one(sp, "perfUnusedEvalDaysSlider")
        assert unused_slider.property("from") == 30 and unused_slider.property("to") == 365 and unused_slider.property("value") == 90
        assert find_one(sp, "perfAutoPermDeleteSwitch").property("checked") is False

        # Trigger controls and verify backend contract slots fire (switches, sliders, buttons)
        auto_sw = find_one(sp, "perfAutoLearningSwitch")
        auto_sw.setProperty("checked", False)
        auto_sw.toggled.emit()
        auto_sw.setProperty("checked", True)
        auto_sw.toggled.emit()
        games_sw = find_one(sp, "perfPauseInGamesSwitch")
        games_sw.setProperty("checked", False)
        games_sw.toggled.emit()
        arch_slider.setProperty("value", 45)
        arch_slider.moved.emit()
        unused_slider.setProperty("value", 120)
        unused_slider.moved.emit()
        find_one(sp, "perfPauseLearningBtn").clicked.emit()
        find_one(sp, "perfResumeLearningBtn").clicked.emit()
        find_one(sp, "perfRunMaintenanceNowBtn").clicked.emit()
        find_one(sp, "perfUndoLastMaintenanceBtn").clicked.emit()
        QTest.qWait(30)
        assert ("setLearningAutoEnabled", False) in fake_lrn.calls, fake_lrn.calls
        assert ("updateLearningPerfSetting", "pauseInGames", False) in fake_lrn.calls, fake_lrn.calls
        assert ("updateLearningPerfSetting", "archiveRetentionDays", 45) in fake_lrn.calls, fake_lrn.calls
        assert ("updateLearningPerfSetting", "unusedEvalDays", 120) in fake_lrn.calls, fake_lrn.calls
        assert any(c[0] == "pauseLearningManually" for c in fake_lrn.calls), fake_lrn.calls
        assert ("resumeLearningManually",) in fake_lrn.calls, fake_lrn.calls
        assert ("runMaintenanceNow",) in fake_lrn.calls, fake_lrn.calls
        assert ("undoLastMaintenance",) in fake_lrn.calls, fake_lrn.calls

        # Verify SettingsPage loads cleanly even when learning context is absent (null-safe)
        engine_null = QQmlApplicationEngine()
        warnings_null = []
        engine_null.warnings.connect(lambda ws: warnings_null.extend(str(w.toString()) for w in ws))
        engine_null.rootContext().setContextProperty("backend", controller)
        comp_null = QQmlComponent(engine_null, QUrl.fromLocalFile(str(ui_dir / "SettingsPage.qml")))
        assert comp_null.status() == QQmlComponent.Status.Ready, [e.toString() for e in comp_null.errors()]
        sp_null = comp_null.create()
        assert sp_null is not None
        assert sp_null.openCategoryByKey("learning_performance") is True
        QTest.qWait(50)
        assert warnings_null == [], f"Null-learning SettingsPage warnings: {warnings_null}"
        del engine_null

        # Narrow 680px layout sanity check (0 warnings)
        sp.setWidth(680)
        QTest.qWait(50)
        assert warnings2 == [], f"SettingsPage QML warnings at 680px: {warnings2}"

        controller.close()
        win1.close()
        win2.close()
        del engine1, engine2, engine_real

print("OK: CP3 LearningCenterPage + SettingsPage QML verification passed")
'''


class LearningCenterAndPerfSettingsUiTests(unittest.TestCase):
    def test_qml_pages_load_cleanly_and_expose_required_controls(self) -> None:
        env = {
            **os.environ,
            "QT_QPA_PLATFORM": "offscreen",
            "QSG_RHI_BACKEND": "software",
            "PYTHONPATH": str(PROJECT / "src"),
        }
        proc = subprocess.run(
            [sys.executable, "-c", _QML_VERIFY_SCRIPT, str(PROJECT / "src" / "yaver_linux" / "ui")],
            capture_output=True,
            text=True,
            env=env,
            timeout=90,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"Offscreen QML verification failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}",
        )
        self.assertIn("OK: CP3 LearningCenterPage + SettingsPage QML verification passed", proc.stdout)


if __name__ == "__main__":
    unittest.main()

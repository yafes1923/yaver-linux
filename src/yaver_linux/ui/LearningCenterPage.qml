import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

// Öğrenme Merkezi — 3 Ana Sekme (Genel Bakış, Öğrendiklerim, Beceriler) + Gelişmiş Ayrıntılar.
// Tema uyumlu (Obsidian Black / Classic Blue / Kumtaşı), sade Türkçe, >=11px yazı boyutları, 680px dar pencere uyumlu.
Item {
    id: root
    objectName: "learningCenterPage"
    Theme { id: theme }

    signal openLearningPerfSettingsRequested()

    // Ana 3 sekme: 0 = Genel Bakış, 1 = Öğrendiklerim, 2 = Beceriler
    property int activeTab: 0
    // What Yaver came with and what was learned on this computer are two lists. A new installation has only the first.
    readonly property var builtinModel: lrn && lrn.builtinMethods ? lrn.builtinMethods : []
    readonly property int personalCount: (cnt.lessons_active || 0) + (cnt.lessons_candidate || 0)
    property string knowledgeChoice: ""
    readonly property bool builtinShown: builtinModel.length > 0 && (knowledgeChoice === "builtin" || (knowledgeChoice === "" && personalCount === 0))
    // Gelişmiş ayrıntılar (Deneyimler, Profiller, Geliştirme Önerileri & Araştırma) silinmeden erişilebilir
    property bool advancedDetailsOpen: false
    // 0 = Deneyimler, 1 = Teknik ve Donanım Profilleri, 2 = Geliştirme Önerileri ve Araştırma
    property int advancedSubTab: 0

    property bool researchOpen: false
    property bool overviewTechExpanded: false
    property bool profilesTechExpanded: false
    property string selectedSkillCategoryKey: "all"
    property string expandedEpisodeId: ""
    property string expandedLessonId: ""
    property string expandedSkillId: ""
    property string expandedProposalId: ""
    property string expandedResearchId: ""
    property string expandedGuardId: ""
    property string pendingActionKind: ""
    property string pendingActionTarget: ""
    property string pendingActionExtra: ""
    property string pendingActionTitle: ""
    property string pendingActionBody: ""
    property string editingLessonId: ""
    property string editingLessonTitle: ""
    property string editingLessonBody: ""

    readonly property var lrn: (typeof learning !== "undefined" && learning) ? learning : null
    readonly property var cfg: lrn && lrn.settings ? lrn.settings : ({})
    readonly property var cnt: lrn && lrn.counts ? lrn.counts : ({})
    readonly property var impact: lrn && lrn.impactMetrics ? lrn.impactMetrics : ({})
    readonly property var measurable: lrn && lrn.measurableStats ? lrn.measurableStats : ({})
    readonly property var trendSummary: (lrn && typeof lrn.learningTrendSummary !== "undefined" && lrn.learningTrendSummary) ? lrn.learningTrendSummary : ({})
    readonly property var resourcePrefs: (lrn && typeof lrn.learningResourcePrefs !== "undefined" && lrn.learningResourcePrefs) ? lrn.learningResourcePrefs : ({})
    readonly property var recentLessons: lrn && lrn.recentLessons ? lrn.recentLessons : []
    readonly property var staleLessonsModel: lrn && lrn.staleLessons ? lrn.staleLessons : []
    readonly property var comparisonRowsModel: lrn && lrn.comparisonRows ? lrn.comparisonRows : []
    readonly property var episodesModel: lrn && lrn.episodes ? lrn.episodes : []
    readonly property var lessonsModel: lrn && lrn.lessons ? lrn.lessons : []
    readonly property var skillsModel: lrn ? (lrn.learnedSkillsList || lrn.skillsList || []) : []
    readonly property var bundledSkillsModel: lrn && lrn.bundledSkillsList ? lrn.bundledSkillsList : []
    readonly property var envSummary: lrn && lrn.environmentSummary ? lrn.environmentSummary : ({})
    readonly property var desktopProfilesModel: lrn && lrn.desktopProfiles ? lrn.desktopProfiles : []
    readonly property var guardianProfilesModel: lrn && lrn.guardianProfiles ? lrn.guardianProfiles : []
    readonly property var proposalsModel: lrn && lrn.proposalsList ? lrn.proposalsList : []
    readonly property var researchRunsModel: lrn && lrn.researchRuns ? lrn.researchRuns : []
    readonly property var researchGuardModel: lrn && lrn.researchGuardEvents ? lrn.researchGuardEvents : []
    readonly property var researchState: lrn && lrn.researchStatus ? lrn.researchStatus : ({})
    readonly property var researchProg: lrn && lrn.researchProgress ? lrn.researchProgress : ({})
    readonly property var obsSummary: lrn && lrn.observationSummary ? lrn.observationSummary : ({})

    // Öğrenme durumu (defensive / fallback)
    readonly property string effectiveLearningState: {
        if (lrn && typeof lrn.learningState === "string" && lrn.learningState.length > 0)
            return lrn.learningState
        if (lrn && typeof lrn.learningManualPaused === "boolean" && lrn.learningManualPaused)
            return "manually_paused"
        if (lrn && typeof lrn.learningAutoEnabled === "boolean")
            return lrn.learningAutoEnabled ? "active" : "manually_off"
        return root.cfg.enabled === false ? "manually_off" : "active"
    }
    readonly property string effectiveLearningStateLabel: {
        if (lrn && typeof lrn.learningStateLabelTr === "string" && lrn.learningStateLabelTr.length > 0)
            return lrn.learningStateLabelTr
        if (root.effectiveLearningState === "manually_off") return "Öğrenme kapalı"
        if (root.effectiveLearningState === "manually_paused") return "Geçici olarak duraklatıldı"
        if (root.effectiveLearningState === "auto_paused") return "Otomatik duraklatıldı"
        return root.cfg.observe_only ? "Yalnızca gözlemleme modu açık" : "Öğrenme etkin"
    }
    readonly property string effectivePauseReason: {
        if (lrn && typeof lrn.learningPauseReasonTr === "string" && lrn.learningPauseReasonTr.length > 0)
            return lrn.learningPauseReasonTr
        if (root.effectiveLearningState === "manually_off")
            return "Otomatik öğrenme kullanıcı tercihiyle kapalı. Mevcut beceriler ve gerçek zamanlı Muhafız güvenliği çalışmaya devam eder."
        if (root.effectiveLearningState === "manually_paused")
            return "Öğrenme kullanıcı tarafından geçici olarak duraklatıldı. İstediğiniz zaman yeniden başlatabilirsiniz."
        if (root.effectiveLearningState === "auto_paused")
            return "Yüksek sistem yükü veya oyun modu nedeniyle otomatik duraklatıldı; koşul kalkınca devam eder."
        return ""
    }

    readonly property bool speedMeasured: Boolean(impact && impact.speed_gain && impact.speed_gain.measured)
    readonly property bool errorMeasured: Boolean(impact && impact.error_prevention && impact.error_prevention.measured)
    readonly property bool quotaMeasured: Boolean(impact && impact.quota_saving && impact.quota_saving.measured)
    readonly property bool anyImpactMeasured: Boolean(
        (impact && impact.any_measured && (speedMeasured || errorMeasured || quotaMeasured))
        || (measurable && measurable.sufficient_data)
    )

    readonly property int usefulLessonCount: {
        if (root.trendSummary && root.trendSummary.usefulCount !== undefined && root.trendSummary.usefulCount !== null)
            return Number(root.trendSummary.usefulCount)
        return Number(root.cnt.lessons_active || 0)
    }
    readonly property int reviewNeededCount: {
        if (root.trendSummary && root.trendSummary.reviewNeededCount !== undefined && root.trendSummary.reviewNeededCount !== null)
            return Number(root.trendSummary.reviewNeededCount)
        return Number(root.cnt.review_badge || 0)
    }
    readonly property var recentHighlightsModel: {
        if (root.trendSummary && root.trendSummary.recentHighlights && root.trendSummary.recentHighlights.length > 0)
            return root.trendSummary.recentHighlights
        return root.recentLessons
    }

    readonly property var defaultSkillCategoryDefs: [
        { category_key: "core_system", category_label_tr: "Temel sistem becerileri" },
        { category_key: "desktop_browser", category_label_tr: "Masaüstü ve tarayıcı" },
        { category_key: "research_news", category_label_tr: "Araştırma ve haberler" },
        { category_key: "files_documents", category_label_tr: "Dosya ve belge işlemleri" },
        { category_key: "system_security", category_label_tr: "Sistem ve güvenlik" },
        { category_key: "personal_skills", category_label_tr: "Kişisel beceriler" }
    ]

    readonly property var skillCategoryGroups: {
        if (lrn && typeof lrn.skillsByCategory !== "undefined" && lrn.skillsByCategory && lrn.skillsByCategory.length > 0)
            return lrn.skillsByCategory
        return root._buildFallbackSkillGroups(root.bundledSkillsModel, root.skillsModel)
    }

    readonly property var visibleSkillCategoryGroups: {
        var groups = root.skillCategoryGroups || []
        if (root.selectedSkillCategoryKey === "all")
            return groups
        var out = []
        for (var i = 0; i < groups.length; i++) {
            var g = groups[i]
            if (String(g.category_key || "") === root.selectedSkillCategoryKey)
                out.push(g)
        }
        return out
    }

    readonly property var freqKeys: ["manual", "daily", "every_3_days", "weekly"]
    readonly property var freqLabels: ["Yalnız elle", "Günlük", "3 günde bir", "Haftalık"]

    function _callLrn(methodName, arg1, arg2, arg3) {
        if (!lrn) return false
        var fn = lrn[methodName]
        if (typeof fn !== "function") return false
        if (arguments.length === 1) fn()
        else if (arguments.length === 2) fn(arg1)
        else if (arguments.length === 3) fn(arg1, arg2)
        else fn(arg1, arg2, arg3)
        return true
    }

    function callProtectLesson(lessonId, protectFlag) {
        if (!root._callLrn("protectLesson", String(lessonId), Boolean(protectFlag))) {
            if (lrn) lrn.togglePinLesson(String(lessonId), Boolean(protectFlag))
        }
    }

    function callPinLesson(lessonId, pinFlag) {
        if (!root._callLrn("pinLesson", String(lessonId), Boolean(pinFlag))) {
            if (lrn) lrn.togglePinLesson(String(lessonId), Boolean(pinFlag))
        }
    }

    function callArchiveLesson(lessonId) {
        if (!root._callLrn("archiveLesson", String(lessonId))) {
            if (lrn) lrn.setLessonStatus(String(lessonId), "archived")
        }
    }

    function callPermanentlyDeleteLesson(lessonId) {
        if (!root._callLrn("permanentlyDeleteLesson", String(lessonId))) {
            if (lrn) lrn.deleteLesson(String(lessonId))
        }
    }

    function callRunMaintenanceNow() {
        if (!lrn) return
        var fn = lrn["runMaintenanceNow"]
        if (typeof fn === "function") {
            try {
                fn("auto")
            } catch (err) {
                try { fn() } catch (err2) {}
            }
        }
    }

    function callUndoLastMaintenance() {
        root._callLrn("undoLastMaintenance")
    }

    function callResumeLearning() {
        if (!root._callLrn("resumeLearningManually")) {
            if (lrn) lrn.setSettingBool("enabled", true)
        }
    }

    function openLearningPerformanceSettings() {
        root.openLearningPerfSettingsRequested()
        var win = root.Window.window
        if (win && typeof win.openPage === "function") {
            if (typeof win._pendingSettingsCategory !== "undefined")
                win._pendingSettingsCategory = SettingsCategories.indexOf("learning_performance")
            win.openPage("settings")
        }
    }

    function selectMainTab(idx) {
        root.advancedDetailsOpen = false
        root.activeTab = idx
    }

    function openAdvancedSubTab(subIdx) {
        root.advancedSubTab = subIdx
        root.advancedDetailsOpen = true
    }

    function _mapFallbackCategoryKey(item, isLearned) {
        if (isLearned) return "personal_skills"
        var raw = String(item.category || item.category_tr || "").toLowerCase()
        if (raw.indexOf("masa") >= 0 || raw.indexOf("desktop") >= 0 || raw.indexOf("taray") >= 0 || raw.indexOf("browser") >= 0 || raw.indexOf("web") >= 0 || raw.indexOf("oyun") >= 0)
            return "desktop_browser"
        if (raw.indexOf("ara") >= 0 || raw.indexOf("haber") >= 0 || raw.indexOf("research") >= 0 || raw.indexOf("news") >= 0 || raw.indexOf("internet") >= 0)
            return "research_news"
        if (raw.indexOf("dosya") >= 0 || raw.indexOf("belge") >= 0 || raw.indexOf("file") >= 0 || raw.indexOf("office") >= 0 || raw.indexOf("pdf") >= 0 || raw.indexOf("medya") >= 0)
            return "files_documents"
        if (raw.indexOf("güven") >= 0 || raw.indexOf("guven") >= 0 || raw.indexOf("security") >= 0 || raw.indexOf("muhaf") >= 0 || raw.indexOf("gizli") >= 0 || raw.indexOf("yedek") >= 0 || raw.indexOf("ağ") >= 0 || raw.indexOf("network") >= 0)
            return "system_security"
        return "core_system"
    }

    function _buildFallbackSkillGroups(bundledList, learnedList) {
        var buckets = {}
        var defs = root.defaultSkillCategoryDefs
        for (var i = 0; i < defs.length; i++) {
            buckets[defs[i].category_key] = []
        }
        var addItem = function(src, isLearned) {
            var ck = root._mapFallbackCategoryKey(src, isLearned)
            var slug = String(src.slug || src.id || "")
            var name = String(src.name || src.title_tr || "Beceri")
            var summary = String(src.plain_summary_tr || src.description_tr || "")
            var exCmd = String(src.example_command_tr || "")
            if (!exCmd) {
                exCmd = isLearned
                    ? ("«" + name + "» yöntemini uygula")
                    : ("«" + name + "» için yardım et")
            }
            var tier = String(src.protection_tier || (isLearned ? "personal" : "core"))
            var tierLabel = String(src.protection_label_tr || (tier === "core" ? "Zorunlu temel" : (tier === "protected" ? "Korunan" : "Kişisel")))
            var canDel = (typeof src.can_delete === "boolean") ? src.can_delete : (isLearned && tier !== "core" && tier !== "protected")
            buckets[ck].push({
                id: slug,
                slug: slug,
                name: name,
                plain_summary_tr: summary,
                example_command_tr: exCmd,
                protection_tier: tier,
                protection_label_tr: tierLabel,
                enabled: (typeof src.enabled === "boolean") ? src.enabled : (src.status === "active"),
                can_delete: canDel,
                is_bundled: !isLearned,
                is_evolved: Boolean(src.is_evolved),
                execution_mode: String(src.execution_mode || ""),
                status: String(src.status || "active"),
                integrity_ok: src.integrity_ok !== false,
                technical_details_tr: String(src.technical_details_tr || ""),
                content_md: String(src.content_md || ""),
                confidence_meaning_tr: String(src.confidence_meaning_tr || "")
            })
        }
        for (var b = 0; b < (bundledList || []).length; b++) addItem(bundledList[b], false)
        for (var l = 0; l < (learnedList || []).length; l++) addItem(learnedList[l], true)
        var out = []
        for (var d = 0; d < defs.length; d++) {
            out.push({
                category_key: defs[d].category_key,
                category_label_tr: defs[d].category_label_tr,
                items: buckets[defs[d].category_key]
            })
        }
        return out
    }

    function countLabel(label, n) {
        return Number(n || 0) > 0 ? (label + " (" + n + ")") : label
    }

    function formatTrendWindow(val, fallbackLabel) {
        if (val === undefined || val === null) return fallbackLabel
        if (typeof val === "string") return val.length > 0 ? val : fallbackLabel
        if (typeof val === "number") return String(val) + " yeni doğrulanan kayıt"
        if (typeof val === "object") {
            if (val.summary_tr) return String(val.summary_tr)
            var parts = []
            if (val.learned !== undefined) parts.push(String(val.learned) + " öğrenilen")
            if (val.useful !== undefined) parts.push(String(val.useful) + " faydalı")
            if (val.cleaned !== undefined) parts.push(String(val.cleaned) + " temizlenen")
            if (val.episodes !== undefined) parts.push(String(val.episodes) + " görev")
            if (parts.length > 0) return parts.join(" · ")
        }
        return fallbackLabel
    }

    function lessonProtectionTier(les) {
        if (!les) return "cleanable"
        var raw = String(les.protection_tier || "").toLowerCase()
        if (raw === "core" || raw === "mandatory") return "core"
        if (raw === "protected") return "protected"
        if (raw === "pinned") return "pinned"
        if (raw === "cleanable") return "cleanable"
        if (Boolean(les.is_mandatory) || Boolean(les.mandatory) || String(les.kind || "") === "core_rule") return "core"
        if (Boolean(les.protected)) return "protected"
        if (Boolean(les.pinned)) return "pinned"
        return "cleanable"
    }

    function lessonProtectionLabel(les) {
        if (les && les.protection_label_tr) return String(les.protection_label_tr)
        var t = root.lessonProtectionTier(les)
        if (t === "core") return "Zorunlu temel"
        if (t === "protected") return "Korunan"
        if (t === "pinned") return "Sabitli"
        return "Temizlenebilir"
    }

    function lessonProtectionColor(les) {
        var t = root.lessonProtectionTier(les)
        if (t === "core") return theme.info
        if (t === "protected") return theme.success
        if (t === "pinned") return theme.accent
        return theme.muted
    }

    function lessonPermanentDeleteBlocked(les) {
        if (!les) return true
        if (typeof les.can_permanently_delete === "boolean") return !les.can_permanently_delete
        var t = root.lessonProtectionTier(les)
        return t === "core" || t === "pinned" || t === "protected" || Boolean(les.pinned) || Boolean(les.protected)
    }

    function lessonDeleteBlockReason(les) {
        var t = root.lessonProtectionTier(les)
        if (t === "core") return "Zorunlu temel kayıtlar kalıcı olarak kaldırılamaz."
        if (t === "pinned") return "Sabitli kayıtlar kalıcı olarak kaldırılamaz; önce sabitlemeyi kaldırın."
        if (t === "protected") return "Korunan kayıtlar kalıcı olarak kaldırılamaz; önce korumayı kaldırın."
        return ""
    }

    function requestConfirm(kind, target, title, body, destructive, extra) {
        root.pendingActionKind = kind
        root.pendingActionTarget = target
        root.pendingActionExtra = extra || ""
        root.pendingActionTitle = title
        root.pendingActionBody = body
        confirmDialog.destructive = Boolean(destructive)
        confirmDialog.confirmText = destructive ? "Onayla ve Kaldır" : "Onayla"
        confirmDialog.open()
    }

    function openEditLesson(les) {
        if (!les) return
        root.editingLessonId = String(les.id || "")
        root.editingLessonTitle = String(les.raw_title_tr || les.title_tr || "")
        root.editingLessonBody = String(les.raw_lesson_tr || les.lesson_tr || "")
        editLessonDialog.open()
    }

    function executeConfirmedAction() {
        if (!lrn) return
        if (root.pendingActionKind === "delete_lesson") root.callPermanentlyDeleteLesson(root.pendingActionTarget)
        else if (root.pendingActionKind === "cleanup_stale_lessons") lrn.cleanupStaleLessons()
        else if (root.pendingActionKind === "delete_episode") lrn.deleteEpisode(root.pendingActionTarget)
        else if (root.pendingActionKind === "approve_skill") lrn.approveSkill(root.pendingActionTarget)
        else if (root.pendingActionKind === "delete_skill") lrn.deleteSkill(root.pendingActionTarget)
        else if (root.pendingActionKind === "reset_bundled_skill") lrn.resetBundledSkill(root.pendingActionTarget)
        else if (root.pendingActionKind === "apply_proposal") lrn.actOnProposal(root.pendingActionTarget, "approve_apply")
        else if (root.pendingActionKind === "rollback_proposal") lrn.actOnProposal(root.pendingActionTarget, "rollback")
        else if (root.pendingActionKind === "delete_proposal") lrn.deleteProposal(root.pendingActionTarget)
        else if (root.pendingActionKind === "delete_research_run") lrn.deleteResearchRun(root.pendingActionTarget)
        else if (root.pendingActionKind === "delete_research_group") lrn.deleteResearchRunsCsv(root.pendingActionTarget)
        else if (root.pendingActionKind === "clear_research_history") lrn.clearResearchHistory(root.pendingActionTarget)
        else if (root.pendingActionKind === "archive_all_lessons") lrn.archiveAllLessons()
        else if (root.pendingActionKind === "archive_category") lrn.setCategoryStatus(root.pendingActionTarget, "archived")
        else if (root.pendingActionKind === "reset_desktop") lrn.resetDesktopProfiles()
        else if (root.pendingActionKind === "reset_guardian") lrn.resetGuardianProfiles()
        else if (root.pendingActionKind === "reset_single_guardian") lrn.resetSingleGuardianProfile(root.pendingActionTarget, root.pendingActionExtra)
    }

    function toneColor(name) {
        if (name === "success") return theme.success
        if (name === "warning") return theme.warning
        if (name === "danger") return theme.danger
        if (name === "accent") return theme.accent
        if (name === "info") return theme.info
        return theme.muted
    }

    function learningStateColor() {
        if (root.effectiveLearningState === "active") return theme.success
        if (root.effectiveLearningState === "manually_paused" || root.effectiveLearningState === "auto_paused") return theme.warning
        return theme.muted
    }

    function outcomeTone(oc) {
        if (oc === "first_attempt_success" || oc === "recovered_success") return theme.success
        if (oc === "partial") return theme.warning
        if (oc === "failed") return theme.danger
        return theme.muted
    }

    function outcomeLabel(oc) {
        if (oc === "first_attempt_success") return "İlk denemede tamamlandı"
        if (oc === "recovered_success") return "Alternatifle tamamlandı"
        if (oc === "partial") return "Kısmen tamamlandı"
        if (oc === "failed") return "Tamamlanamadı"
        return "İptal edildi"
    }

    function statusTone(st) {
        if (st === "active" || st === "applied" || st === "completed") return theme.success
        if (st === "candidate" || st === "verified_awaiting_owner" || st === "paused") return theme.warning
        if (st === "quarantined" || st === "tampered" || st === "failed_verification" || st === "blocked" || st === "failed") return theme.danger
        return theme.muted
    }

    function statusLabel(st) {
        if (st === "active") return "Etkin"
        if (st === "candidate") return "Doğrulanıyor"
        if (st === "archived") return "Arşivde"
        if (st === "deprecated") return "Güncelliğini yitirdi"
        if (st === "quarantined") return "Engellendi"
        if (st === "tampered") return "Değiştirilmiş"
        if (st === "disabled") return "Devre dışı"
        if (st === "verified_awaiting_owner") return "Onayınızı bekliyor"
        if (st === "applied") return "Uygulandı"
        if (st === "rejected") return "Reddedildi"
        if (st === "rolled_back") return "Geri alındı"
        if (st === "completed") return "Tamamlandı"
        if (st === "no_new_gain") return "Yeni kazanım yok"
        if (st === "paused") return "Duraklatıldı"
        if (st === "blocked") return "Engellendi"
        if (st === "failed") return "Erişilemedi"
        return "Bilinmiyor"
    }

    onVisibleChanged: {
        if (lrn) lrn.setShown(visible)
    }
    Component.onCompleted: if (lrn) lrn.setShown(visible)
    Component.onDestruction: if (lrn) lrn.setShown(false)

    ColumnLayout {
        anchors.fill: parent
        spacing: 14

        // Üst çubuk: YALNIZ 3 ana sekme + Gelişmiş ayrıntılar geçişi + Yenile
        RowLayout {
            Layout.fillWidth: true
            spacing: 10

            Flow {
                id: mainTabsFlow
                objectName: "learningMainTabs"
                Layout.fillWidth: true
                spacing: 8

                TabAction {
                    objectName: "tabLearningOverview"
                    text: "Genel Bakış"
                    selected: !root.advancedDetailsOpen && root.activeTab === 0
                    onClicked: root.selectMainTab(0)
                }
                TabAction {
                    objectName: "tabLearningLessons"
                    text: root.countLabel("Bilgi ve Yöntemler", root.builtinModel.length + root.personalCount)
                    selected: !root.advancedDetailsOpen && root.activeTab === 1
                    onClicked: root.selectMainTab(1)
                }
                TabAction {
                    objectName: "tabLearningSkills"
                    text: root.countLabel("Beceriler", root.cnt.skills_catalog_total !== undefined ? root.cnt.skills_catalog_total : ((root.cnt.skills_core_total || 0) + (root.cnt.skills_bundled_total || 0) + (root.cnt.skills_active || 0) + (root.cnt.skills_candidate || 0)))
                    selected: !root.advancedDetailsOpen && root.activeTab === 2
                    onClicked: root.selectMainTab(2)
                }
            }

            ActionButton {
                objectName: "advancedDetailsToggleBtn"
                compact: true
                quiet: !root.advancedDetailsOpen
                selected: root.advancedDetailsOpen
                glyph: "sliders"
                text: root.advancedDetailsOpen ? "Ana görünüme dön" : "Gelişmiş ayrıntılar"
                onClicked: root.advancedDetailsOpen = !root.advancedDetailsOpen
            }

            ActionButton {
                objectName: "refreshLearningBtn"
                compact: true
                quiet: true
                glyph: "refresh"
                text: "Yenile"
                onClicked: if (lrn) lrn.refreshFromUser()
            }
        }

        StatusBadge {
            objectName: "learningStatusBadge"
            visible: Boolean(lrn && lrn.statusMessage && lrn.statusMessage.length > 0)
            text: lrn ? String(lrn.statusMessage || "") : ""
            tone: lrn ? String(lrn.statusTone || "success") : "success"
        }

        StackLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            currentIndex: root.advancedDetailsOpen ? 3 : root.activeTab

            // =================================================================
            // ANA SEKME 0: GENEL BAKIŞ
            // =================================================================
            HsTab {
                Layout.fillWidth: true
                Layout.fillHeight: true
                sourceComponent: LearnOverviewTab { }
            }

            // =================================================================
            // ANA SEKME 1: ÖĞRENDİKLERİM (Sade Türkçe + Tekil Aç/Kapat + Koruma)
            // =================================================================
            HsTab {
                Layout.fillWidth: true
                Layout.fillHeight: true
                sourceComponent: LearnLessonsTab { }
            }

            // =================================================================
            // ANA SEKME 2: BECERİLER (6 Kategori Grubunda Gösterim)
            // =================================================================
            Loader {
                Layout.fillWidth: true
                Layout.fillHeight: true
                active: root.activeTab === 2 && !root.advancedDetailsOpen
                sourceComponent: LearnSkillsTab { }
            }

            // =================================================================
            // GELİŞMİŞ AYRINTILAR (Deneyimler, Profiller, Öneriler ve Araştırma)
            // =================================================================
            HsTab {
                Layout.fillWidth: true
                Layout.fillHeight: true
                sourceComponent: LearnAdvancedTab { }
            }
        }
    }

    // Fiziksel tıklama gerektiren onay penceresi
    UiDialog {
        id: confirmDialog
        objectName: "learningConfirmDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        title: root.pendingActionTitle
        hasActions: true
        glyph: confirmDialog.destructive ? "alert" : "shield"
        tone: confirmDialog.destructive ? "warning" : ""
        contentItem: Text {
            text: root.pendingActionBody
            wrapMode: Text.WordWrap
            color: theme.textSecondary
            font.pixelSize: 13
            textFormat: Text.PlainText
        }
        onAccepted: root.executeConfirmedAction()
    }

    // Ders düzenleme penceresi
    UiDialog {
        id: editLessonDialog
        objectName: "editLessonDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        title: "Öğrenme Kaydını Düzenle"
        hasActions: true
        glyph: "bulb"
        confirmText: "Kaydet"
        preferredWidth: 540
        contentItem: ColumnLayout {
            spacing: 10
            Text {
                Layout.fillWidth: true
                text: "Başlık"
                color: theme.textSecondary
                font.pixelSize: 12
                font.weight: Font.Medium
                textFormat: Text.PlainText
            }
            SettingInput {
                id: editLessonTitleField
                objectName: "editLessonTitleField"
                Layout.fillWidth: true
                text: root.editingLessonTitle
                placeholderText: "Kayıt başlığı..."
                onTextEdited: root.editingLessonTitle = text
            }
            Text {
                Layout.fillWidth: true
                text: "Açıklama"
                color: theme.textSecondary
                font.pixelSize: 12
                font.weight: Font.Medium
                textFormat: Text.PlainText
            }
            SettingArea {
                id: editLessonBodyField
                objectName: "editLessonBodyField"
                Layout.fillWidth: true
                Layout.preferredHeight: 110
                wrapMode: TextEdit.Wrap
                text: root.editingLessonBody
                placeholderText: "Öğrenilen yöntem veya kullanıcı tercihi..."
                onTextChanged: root.editingLessonBody = text
            }
            Text {
                Layout.fillWidth: true
                text: "Güvenlik sınırı: Öğrenme kayıtları güvenlik kurallarını, onay sınırlarını veya kullanıcı yetkilerini değiştiremez."
                color: theme.muted
                font.pixelSize: 12
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
            }
        }
        onAccepted: {
            if (lrn && root.editingLessonId.length > 0) {
                lrn.editLesson(root.editingLessonId, root.editingLessonTitle, root.editingLessonBody)
            }
        }
    }
}

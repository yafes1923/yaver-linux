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
                win._pendingSettingsCategory = 8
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
        if (visible && lrn) lrn.refresh()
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
            UiScrollView {
                id: overviewScroll
                objectName: "overviewScrollView"
                Layout.fillWidth: true
                Layout.fillHeight: true
                contentWidth: availableWidth

                ColumnLayout {
                    width: Math.max(0, overviewScroll.availableWidth - 10)
                    spacing: 14

                    // 1. Öğrenme durumu bandı + doğrudan Öğrenme ve Performans Ayarları düğmesi
                    SurfaceCard {
                        objectName: "learningHeroCard"
                        Layout.fillWidth: true
                        implicitHeight: heroCol.implicitHeight + 34
                        border.color: {
                            var c = root.learningStateColor()
                            return Qt.rgba(c.r, c.g, c.b, 0.42)
                        }

                        ColumnLayout {
                            id: heroCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 17 }
                            spacing: 12

                            Flow {
                                Layout.fillWidth: true
                                spacing: 12

                                RowLayout {
                                    width: Math.min(parent.width, Math.max(280, parent.width - 260))
                                    spacing: 12

                                    Rectangle {
                                        width: 44
                                        height: 44
                                        radius: 12
                                        readonly property color heroInk: root.learningStateColor()
                                        color: Qt.rgba(heroInk.r, heroInk.g, heroInk.b, 0.14)
                                        border.width: 1
                                        border.color: Qt.rgba(heroInk.r, heroInk.g, heroInk.b, 0.38)
                                        LineIcon {
                                            anchors.centerIn: parent
                                            width: 22
                                            height: 22
                                            kind: "bulb"
                                            ink: parent.heroInk
                                        }
                                    }

                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 3

                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            Text {
                                                objectName: "learningHeroTitle"
                                                Layout.fillWidth: true
                                                text: root.effectiveLearningStateLabel
                                                color: theme.text
                                                font.pixelSize: 17
                                                font.weight: Font.DemiBold
                                                wrapMode: Text.WordWrap
                                                textFormat: Text.PlainText
                                            }
                                            Rectangle {
                                                objectName: "learningStatePill"
                                                implicitWidth: statePillTxt.implicitWidth + 14
                                                implicitHeight: 24
                                                radius: 10
                                                readonly property color stc: root.learningStateColor()
                                                color: Qt.rgba(stc.r, stc.g, stc.b, 0.16)
                                                border.width: 1
                                                border.color: Qt.rgba(stc.r, stc.g, stc.b, 0.45)
                                                Text {
                                                    id: statePillTxt
                                                    anchors.centerIn: parent
                                                    text: root.effectiveLearningState === "active"
                                                        ? "Açık"
                                                        : (root.effectiveLearningState === "manually_off" ? "Kapalı" : "Duraklatıldı")
                                                    color: parent.stc
                                                    font.pixelSize: 11
                                                    font.weight: Font.DemiBold
                                                    textFormat: Text.PlainText
                                                }
                                            }
                                        }

                                        Text {
                                            objectName: "learningPauseReasonText"
                                            visible: root.effectivePauseReason.length > 0
                                            Layout.fillWidth: true
                                            text: root.effectivePauseReason
                                            color: root.effectiveLearningState === "manually_off" ? theme.textSecondary : theme.warning
                                            font.pixelSize: 12
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }

                                        Text {
                                            Layout.fillWidth: true
                                            text: "Öğrenme verileri bu cihazda yerel tutulur. İzinlerinizi, mevcut becerilerinizi ve gerçek zamanlı Muhafız korumasını değiştirmez."
                                            color: theme.muted
                                            font.pixelSize: 12
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                    }
                                }

                                Flow {
                                    spacing: 8
                                    ActionButton {
                                        objectName: "resumeLearningQuickBtn"
                                        visible: root.effectiveLearningState === "manually_paused"
                                        compact: true
                                        primary: true
                                        text: "Devam ettir"
                                        onClicked: root.callResumeLearning()
                                    }
                                    ActionButton {
                                        objectName: "openLearningPerfSettingsBtn"
                                        compact: true
                                        primary: root.effectiveLearningState !== "manually_paused"
                                        glyph: "settings"
                                        text: "Öğrenme ve Performans Ayarları"
                                        onClicked: root.openLearningPerformanceSettings()
                                    }
                                    ActionButton {
                                        text: "Yaver ile incele"
                                        quiet: true
                                        visible: typeof backend !== "undefined" && !!backend
                                        enabled: visible && !backend.busy
                                        onClicked: backend.inspectAppContext("learning", "overview")
                                    }
                                }
                            }
                        }
                    }

                    // 2. Tekil dürüst gerçek etki kartı (eski çift impactSectionCard + measurableStatsCard birleştirildi)
                    SurfaceCard {
                        objectName: "impactSectionCard"
                        Layout.fillWidth: true
                        implicitHeight: impactCol.implicitHeight + 32

                        ColumnLayout {
                            id: impactCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
                            spacing: 12

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 2
                                    Text {
                                        text: "Öğrenmenin Gerçek Etkisi"
                                        color: theme.text
                                        font.pixelSize: 15
                                        font.weight: Font.DemiBold
                                        textFormat: Text.PlainText
                                    }
                                    Text {
                                        objectName: "impactStatusSubtitle"
                                        Layout.fillWidth: true
                                        text: String(
                                            root.measurable.status_message_tr
                                            || (root.anyImpactMeasured
                                                ? "Aynı görev türü ve aynı modelde ölçülen doğrulanmış sonuçlar."
                                                : "Yeterli karşılaştırma verisi henüz oluşmadı.")
                                        )
                                        color: root.anyImpactMeasured ? theme.success : theme.muted
                                        font.pixelSize: 12
                                        wrapMode: Text.WordWrap
                                        textFormat: Text.PlainText
                                    }
                                }
                                Rectangle {
                                    implicitWidth: impactBadgeTxt.implicitWidth + 14
                                    implicitHeight: 24
                                    radius: 9
                                    readonly property color tc: root.anyImpactMeasured ? theme.success : theme.muted
                                    color: Qt.rgba(tc.r, tc.g, tc.b, 0.14)
                                    border.width: 1
                                    border.color: Qt.rgba(tc.r, tc.g, tc.b, 0.42)
                                    Text {
                                        id: impactBadgeTxt
                                        anchors.centerIn: parent
                                        text: root.anyImpactMeasured ? "Doğrulanmış Ölçüm" : "Ölçüm Sürüyor"
                                        color: parent.tc
                                        font.pixelSize: 11
                                        font.weight: Font.DemiBold
                                        textFormat: Text.PlainText
                                    }
                                }
                            }

                            // Yetersiz örneklemde dürüst açıklama
                            Rectangle {
                                objectName: "impactUnmeasuredNote"
                                visible: !root.anyImpactMeasured
                                Layout.fillWidth: true
                                implicitHeight: unmeasuredTxt.implicitHeight + 20
                                radius: 10
                                color: theme.surfaceAlt
                                border.width: 1
                                border.color: theme.borderSubtle
                                Text {
                                    id: unmeasuredTxt
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                    text: "Benzer görevlerde yeterli eşdeğer ölçüm henüz birikmedi. Tahmini veya uydurma kazanım oranı gösterilmez; aynı görev türünde gerçek öncesi/sonrası veriler oluştukça hız, hata ve kota farkı burada paylaşılır."
                                    color: theme.textSecondary
                                    font.pixelSize: 12
                                    wrapMode: Text.WordWrap
                                    textFormat: Text.PlainText
                                }
                            }

                            // Ölçülen gerçek kutular (tek kartta tekrarsız)
                            GridLayout {
                                visible: root.anyImpactMeasured
                                Layout.fillWidth: true
                                columns: root.width >= 760 ? 4 : (root.width >= 520 ? 2 : 1)
                                columnSpacing: 10
                                rowSpacing: 10

                                Rectangle {
                                    objectName: "impactSpeedCard"
                                    Layout.fillWidth: true
                                    implicitHeight: spCol.implicitHeight + 20
                                    radius: 10
                                    color: theme.surfaceAlt
                                    border.width: 1
                                    // Olumsuz (yavaşlama) değerler gizlenmez; uyarı rengiyle gösterilir.
                                    readonly property real speedPct: root.speedMeasured
                                        ? Number(root.impact.speed_gain.avg_faster_pct || 0)
                                        : Number(root.measurable.duration_saved_pct || 0)
                                    readonly property color speedTone: speedPct <= -25 ? theme.danger
                                        : (speedPct < -0.05 ? theme.warning : theme.accent)
                                    border.color: speedPct < -0.05 ? Qt.rgba(speedTone.r, speedTone.g, speedTone.b, 0.55)
                                        : (root.speedMeasured ? theme.accentBorder : theme.borderSubtle)
                                    ColumnLayout {
                                        id: spCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 3
                                        Text { text: "Hız ve Süre Farkı"; color: theme.muted; font.pixelSize: 11; font.weight: Font.Medium; textFormat: Text.PlainText }
                                        Text {
                                            objectName: "impactSpeedValue"
                                            Layout.fillWidth: true
                                            text: root.speedMeasured
                                                ? String(root.impact.speed_gain.display_value || "")
                                                : String(root.measurable.duration_saving_tr || "Ölçüm sürüyor")
                                            color: parent.parent.speedTone
                                            font.pixelSize: 15
                                            font.weight: Font.DemiBold
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: root.speedMeasured
                                                ? String(root.impact.speed_gain.display_detail || "")
                                                : "Aynı görev türü ve aynı model"
                                            color: theme.textSecondary
                                            font.pixelSize: 11
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                    }
                                }

                                Rectangle {
                                    objectName: "impactErrorCard"
                                    Layout.fillWidth: true
                                    implicitHeight: errCol.implicitHeight + 20
                                    radius: 10
                                    color: theme.surfaceAlt
                                    border.width: 1
                                    border.color: root.errorMeasured ? Qt.rgba(theme.success.r, theme.success.g, theme.success.b, 0.4) : theme.borderSubtle
                                    ColumnLayout {
                                        id: errCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 3
                                        Text { text: "İlk Denemede Başarı"; color: theme.muted; font.pixelSize: 11; font.weight: Font.Medium; textFormat: Text.PlainText }
                                        Text {
                                            Layout.fillWidth: true
                                            text: root.errorMeasured
                                                ? String(root.impact.error_prevention.display_value || "")
                                                : String(root.measurable.overall_success_rate_tr || "Ölçüm sürüyor")
                                            color: theme.success
                                            font.pixelSize: 15
                                            font.weight: Font.DemiBold
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                        Text {
                                            objectName: "impactErrorDetail"
                                            Layout.fillWidth: true
                                            text: (root.errorMeasured
                                                    ? String(root.impact.error_prevention.display_detail || "") + "\n"
                                                    : "")
                                                + "Tüm görevler: " + String(root.measurable.total_episodes || 0)
                                                + " · Genel başarı " + String(root.measurable.overall_success_rate_tr || "—")
                                            color: theme.textSecondary
                                            font.pixelSize: 11
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                    }
                                }

                                Rectangle {
                                    objectName: "impactQuotaCard"
                                    Layout.fillWidth: true
                                    implicitHeight: qCol.implicitHeight + 20
                                    radius: 10
                                    color: theme.surfaceAlt
                                    border.width: 1
                                    border.color: theme.borderSubtle
                                    ColumnLayout {
                                        id: qCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 3
                                        Text { text: "Kota ve Token Farkı"; color: theme.muted; font.pixelSize: 11; font.weight: Font.Medium; textFormat: Text.PlainText }
                                        // Yalnız token farkı; işlem adımı (araç çağrısı) karşılaştırma satırlarında ayrı gösterilir.
                                        Text {
                                            objectName: "impactQuotaValue"
                                            readonly property real tokPct: Number(root.measurable.token_saved_pct || 0)
                                            Layout.fillWidth: true
                                            text: String(root.measurable.token_saving_tr || "Ölçüm sürüyor")
                                            color: tokPct > 0.05 ? theme.success : (tokPct < -0.05 ? theme.warning : theme.text)
                                            font.pixelSize: 15
                                            font.weight: Font.DemiBold
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Yalnız token ölçümü olan, aynı alandaki görevler · Toplam: "
                                                + String(root.measurable.total_tokens_tr || "Token ölçümü yok")
                                            color: theme.textSecondary
                                            font.pixelSize: 11
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                    }
                                }

                                Rectangle {
                                    objectName: "statStaleLessonsBox"
                                    Layout.fillWidth: true
                                    implicitHeight: slCol.implicitHeight + 20
                                    radius: 10
                                    color: theme.surfaceAlt
                                    border.width: 1
                                    border.color: Number(root.measurable.stale_count || 0) > 0 ? theme.warning : theme.borderSubtle
                                    ColumnLayout {
                                        id: slCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 3
                                        Text { text: "Eskiyen / Kullanılmayan"; color: theme.muted; font.pixelSize: 11; font.weight: Font.Medium; textFormat: Text.PlainText }
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(root.measurable.stale_count || 0) + " kayıt"
                                            color: Number(root.measurable.stale_count || 0) > 0 ? theme.warning : theme.text
                                            font.pixelSize: 15
                                            font.weight: Font.DemiBold
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Ort. süre: " + String(root.measurable.avg_episode_duration_tr || "—")
                                            color: theme.textSecondary
                                            font.pixelSize: 11
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                    }
                                }
                            }

                            // Eşdeğer görev A/B karşılaştırmaları (yalnız gerçek eşdeğer satır varsa)
                            ColumnLayout {
                                objectName: "abComparisonSection"
                                Layout.fillWidth: true
                                spacing: 6
                                visible: root.comparisonRowsModel.length > 0

                                Text {
                                    text: "Öğrenme Öncesi / Sonrası Karşılaştırma"
                                    color: theme.text
                                    font.pixelSize: 13
                                    font.weight: Font.DemiBold
                                    textFormat: Text.PlainText
                                }

                                Text {
                                    objectName: "abComplexityNote"
                                    visible: text.length > 0
                                    Layout.fillWidth: true
                                    text: String(root.measurable.complexity_note_tr || "")
                                    color: theme.warning
                                    font.pixelSize: 11
                                    wrapMode: Text.WordWrap
                                    textFormat: Text.PlainText
                                }

                                Repeater {
                                    model: root.comparisonRowsModel
                                    delegate: Rectangle {
                                        required property var modelData
                                        Layout.fillWidth: true
                                        implicitHeight: cmpRowCol.implicitHeight + 16
                                        radius: 8
                                        color: theme.surfaceAlt
                                        border.width: 1
                                        border.color: theme.borderSubtle
                                        ColumnLayout {
                                            id: cmpRowCol
                                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                            spacing: 3
                                            Text {
                                                Layout.fillWidth: true
                                                text: String(modelData.domain_label_tr || modelData.domain_key || "Görev türü")
                                                    + " · " + String(modelData.provider_tr || "") + " " + String(modelData.model_id || "")
                                                    + " · " + String(modelData.samples_tr || "")
                                                color: theme.text
                                                font.pixelSize: 12
                                                font.weight: Font.DemiBold
                                                wrapMode: Text.WordWrap
                                                textFormat: Text.PlainText
                                            }
                                            Text {
                                                Layout.fillWidth: true
                                                text: "Süre: " + String(modelData.before_duration_tr || "—") + " → " + String(modelData.after_duration_tr || "—")
                                                    + " (" + String(modelData.duration_diff_tr || "—") + ")"
                                                color: Boolean(modelData.duration_improved) ? theme.success
                                                    : (String(modelData.duration_diff_tr || "").indexOf("yavaş") >= 0 ? theme.warning : theme.textSecondary)
                                                font.pixelSize: 11
                                                wrapMode: Text.WordWrap
                                                textFormat: Text.PlainText
                                            }
                                            Text {
                                                Layout.fillWidth: true
                                                text: "Token: " + String(modelData.before_tokens_tr || "—") + " → " + String(modelData.after_tokens_tr || "—")
                                                    + " (" + String(modelData.token_diff_tr || "Ölçüm yok") + ")"
                                                    + " · İşlem adımı (araç çağrısı): " + String(modelData.tools_tr || "—")
                                                    + " · Başarı: " + String(modelData.success_diff_tr || "—")
                                                color: theme.textSecondary
                                                font.pixelSize: 11
                                                wrapMode: Text.WordWrap
                                                textFormat: Text.PlainText
                                            }
                                            Text {
                                                visible: Boolean(modelData.complexity_mismatch)
                                                Layout.fillWidth: true
                                                text: String(modelData.comparability_tr || "")
                                                color: theme.warning
                                                font.pixelSize: 11
                                                wrapMode: Text.WordWrap
                                                textFormat: Text.PlainText
                                            }
                                        }
                                    }
                                }
                            }

                            // Kullanılmayan veya eskiyen ders uyarısı
                            Rectangle {
                                visible: root.staleLessonsModel.length > 0
                                Layout.fillWidth: true
                                implicitHeight: staleWarnCol.implicitHeight + 20
                                radius: 10
                                color: theme.surfaceAlt
                                border.width: 1
                                border.color: Qt.rgba(theme.warning.r, theme.warning.g, theme.warning.b, 0.45)
                                ColumnLayout {
                                    id: staleWarnCol
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                    spacing: 6
                                    Flow {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        Text {
                                            text: "İncelenmesi önerilen eskiyen kayıtlar (" + root.staleLessonsModel.length + ")"
                                            color: theme.warning
                                            font.pixelSize: 12
                                            font.weight: Font.DemiBold
                                            textFormat: Text.PlainText
                                        }
                                        ActionButton {
                                            objectName: "inspectStaleLessonsBtn"
                                            compact: true
                                            quiet: true
                                            text: "Listede göster"
                                            onClicked: {
                                                if (lrn) lrn.setLessonFilter("stale")
                                                root.selectMainTab(1)
                                            }
                                        }
                                        ActionButton {
                                            objectName: "cleanupStaleLessonsBtn"
                                            visible: Number(root.measurable.cleanable_stale_count || 0) > 0
                                            compact: true
                                            tone: "warning"
                                            text: "Eskiyenleri Arşivle"
                                            onClicked: root.requestConfirm(
                                                "cleanup_stale_lessons",
                                                "",
                                                "Eskiyen kayıtları arşivle",
                                                "Uzun süredir kullanılmayan veya düşük başarı oranlı korumasız kayıtlar yedek alındıktan sonra Arşiv'e taşınacak.",
                                                false
                                            )
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // 3. Faydalı yöntemler, incelenmesi gerekenler, beceriler ve 7/30 günlük gelişim özetleri
                    GridLayout {
                        Layout.fillWidth: true
                        columns: root.width >= 760 ? 4 : 2
                        columnSpacing: 12
                        rowSpacing: 12

                        MetricSummaryTile {
                            objectName: "kpiLessons"
                            label: "Faydalı Yöntemler"
                            value: String(root.usefulLessonCount)
                            glyph: "check"
                            toneColor: theme.success
                            onClicked: {
                                if (lrn) lrn.setLessonFilter("active")
                                root.selectMainTab(1)
                            }
                        }
                        MetricSummaryTile {
                            objectName: "kpiReview"
                            label: "İncelenmesi Gereken"
                            value: String(root.reviewNeededCount)
                            glyph: "alert"
                            toneColor: root.reviewNeededCount > 0 ? theme.warning : theme.muted
                            onClicked: {
                                if ((root.cnt.proposals_awaiting || 0) > 0) root.openAdvancedSubTab(2)
                                else if ((root.cnt.lessons_quarantined || 0) > 0) { if (lrn) lrn.setLessonFilter("quarantined"); root.selectMainTab(1) }
                                else { if (lrn) lrn.setLessonFilter("candidate"); root.selectMainTab(1) }
                            }
                        }
                        MetricSummaryTile {
                            objectName: "kpiSkills"
                            label: "Etkin Beceriler"
                            value: String(root.cnt.skills_total_active !== undefined ? root.cnt.skills_total_active : ((root.cnt.skills_core_active || 0) + (root.cnt.skills_bundled_active || 0) + (root.cnt.skills_active || 0)))
                            glyph: "layers"
                            toneColor: theme.accent
                            onClicked: root.selectMainTab(2)
                        }
                        MetricSummaryTile {
                            objectName: "kpiProfilesAndAdvanced"
                            label: "Donanım & Hız Profilleri"
                            value: String(root.cnt.profiles_total || 0)
                            glyph: "gauge"
                            toneColor: theme.accentSoft
                            onClicked: root.openAdvancedSubTab(1)
                        }
                    }

                    Text {
                        objectName: "learningScopeNote"
                        visible: text.length > 0
                        Layout.fillWidth: true
                        text: String((root.trendSummary && root.trendSummary.scopeNoteTr) || "")
                        color: theme.textSecondary
                        font.pixelSize: 11
                        wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
                    }

                    // 4. Son 7 / 30 Günlük Gelişim Özeti Kartı
                    SurfaceCard {
                        objectName: "learningTrendCard"
                        Layout.fillWidth: true
                        implicitHeight: trendCol.implicitHeight + 30
                        ColumnLayout {
                            id: trendCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 15 }
                            spacing: 10

                            Text {
                                text: "Son 7 ve 30 Günlük Gelişim Özeti"
                                color: theme.text
                                font.pixelSize: 15
                                font.weight: Font.DemiBold
                                textFormat: Text.PlainText
                            }

                            GridLayout {
                                Layout.fillWidth: true
                                columns: root.width >= 680 ? 2 : 1
                                columnSpacing: 12
                                rowSpacing: 10

                                Rectangle {
                                    objectName: "trendLast7dBox"
                                    Layout.fillWidth: true
                                    implicitHeight: t7Col.implicitHeight + 20
                                    radius: 10
                                    color: theme.surfaceAlt
                                    border.width: 1
                                    border.color: theme.borderSubtle
                                    ColumnLayout {
                                        id: t7Col
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 4
                                        Text { text: "Son 7 Gün"; color: theme.accent; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                        Text {
                                            Layout.fillWidth: true
                                            text: root.formatTrendWindow(root.trendSummary.last7d, "Son 7 günde yeni doğrulanmış kayıt birikiyor.")
                                            color: theme.text
                                            font.pixelSize: 13
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                    }
                                }

                                Rectangle {
                                    objectName: "trendLast30dBox"
                                    Layout.fillWidth: true
                                    implicitHeight: t30Col.implicitHeight + 20
                                    radius: 10
                                    color: theme.surfaceAlt
                                    border.width: 1
                                    border.color: theme.borderSubtle
                                    ColumnLayout {
                                        id: t30Col
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 4
                                        Text { text: "Son 30 Gün"; color: theme.success; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                        Text {
                                            Layout.fillWidth: true
                                            text: root.formatTrendWindow(root.trendSummary.last30d, "Son 30 günde biriken faydalı yöntemler burada özetlenir.")
                                            color: theme.text
                                            font.pixelSize: 13
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // 5. Son Öğrenilen Önemli Bilgiler
                    SurfaceCard {
                        objectName: "recentHighlightsCard"
                        Layout.fillWidth: true
                        implicitHeight: recentCol.implicitHeight + 32
                        ColumnLayout {
                            id: recentCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
                            spacing: 10

                            RowLayout {
                                Layout.fillWidth: true
                                Text {
                                    Layout.fillWidth: true
                                    text: "Son Öğrenilen Önemli Bilgiler"
                                    color: theme.text
                                    font.pixelSize: 15
                                    font.weight: Font.DemiBold
                                    textFormat: Text.PlainText
                                }
                                ActionButton {
                                    compact: true
                                    quiet: true
                                    text: "Tümünü gör"
                                    onClicked: root.selectMainTab(1)
                                }
                            }

                            Text {
                                Layout.fillWidth: true
                                visible: root.recentHighlightsModel.length === 0
                                text: "Bu bilgisayarda henüz öğrenilmiş bir şey yok; Yaver çalıştıkça burada görünür." + (root.builtinModel.length > 0 ? " Yaver ile gelen " + root.builtinModel.length + " yöntem “Bilgi ve Yöntemler” sekmesinde hazır." : "")
                                color: theme.textSecondary
                                font.pixelSize: 13
                                wrapMode: Text.WordWrap
                                textFormat: Text.PlainText
                            }

                            Repeater {
                                model: root.recentHighlightsModel
                                delegate: Rectangle {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    implicitHeight: hlCol.implicitHeight + 18
                                    radius: 10
                                    color: theme.surfaceAlt
                                    border.width: 1
                                    border.color: theme.borderSubtle
                                    ColumnLayout {
                                        id: hlCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                                        spacing: 4
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(modelData.what_learned_tr || modelData.title_tr || modelData.display_title_tr || modelData.summary_tr || modelData)
                                            color: theme.text
                                            font.pixelSize: 13
                                            font.weight: Font.DemiBold
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                        Text {
                                            visible: Boolean(modelData.how_used_tr || modelData.detail_tr)
                                            Layout.fillWidth: true
                                            text: String(modelData.how_used_tr || modelData.detail_tr || "")
                                            color: theme.textSecondary
                                            font.pixelSize: 12
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // 6. Kompakt Bakım ve Kapasite Özeti
                    SurfaceCard {
                        id: maintCard
                        objectName: "learningMaintenanceCard"
                        Layout.fillWidth: true
                        implicitHeight: maintCol.implicitHeight + 30
                        readonly property var ms: lrn && lrn.maintenanceSummary ? lrn.maintenanceSummary : ({})
                        readonly property var cap: ms.capacity || ({})
                        readonly property var lastRun: ms.lastRun || ({})

                        ColumnLayout {
                            id: maintCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 15 }
                            spacing: 8

                            Flow {
                                Layout.fillWidth: true
                                spacing: 8
                                Text {
                                    text: "Otomatik Bakım ve Depolama"
                                    color: theme.text
                                    font.pixelSize: 14
                                    font.weight: Font.DemiBold
                                    textFormat: Text.PlainText
                                }
                                ActionButton {
                                    objectName: "btnRunLearningMaintenance"
                                    compact: true
                                    text: "Bakımı şimdi çalıştır"
                                    onClicked: root.callRunMaintenanceNow()
                                }
                                ActionButton {
                                    objectName: "btnUndoLearningMaintenance"
                                    compact: true
                                    quiet: true
                                    text: "Son bakımı geri al"
                                    onClicked: root.callUndoLastMaintenance()
                                }
                            }

                            Text {
                                Layout.fillWidth: true
                                text: String(maintCard.lastRun.summaryTr || "Bilgisayar boşta olduğunda gereksiz tekrarlar ve eskiyen kayıtlar otomatik düzenlenir; temel beceriler ve kişisel hafıza korunur.")
                                color: theme.textSecondary
                                font.pixelSize: 12
                                wrapMode: Text.WordWrap
                                textFormat: Text.PlainText
                            }

                            Text {
                                Layout.fillWidth: true
                                text: "Etkin kayıt: " + String(maintCard.cap.active_lessons || 0) + "/" + String(maintCard.cap.active_lessons_target || 200)
                                    + " · Öğrenilen beceri: " + String(maintCard.cap.active_skills || 0) + "/" + String(maintCard.cap.active_skills_target || 100)
                                    + " · Arşiv: " + String(maintCard.cap.archived_lessons || 0)
                                color: theme.muted
                                font.pixelSize: 11
                                wrapMode: Text.WordWrap
                                textFormat: Text.PlainText
                            }
                        }
                    }
                }
            }

            // =================================================================
            // ANA SEKME 1: ÖĞRENDİKLERİM (Sade Türkçe + Tekil Aç/Kapat + Koruma)
            // =================================================================
            ColumnLayout {
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 12

                Flow {
                    visible: root.builtinModel.length > 0
                    Layout.fillWidth: true
                    spacing: 8
                    TabAction {
                        objectName: "knowledgeBuiltinBtn"
                        text: "Yaver ile gelenler (" + root.builtinModel.length + ")"
                        selected: root.builtinShown
                        onClicked: root.knowledgeChoice = "builtin"
                    }
                    TabAction {
                        objectName: "knowledgePersonalBtn"
                        text: "Bu bilgisayarda öğrenilenler (" + root.personalCount + ")"
                        selected: !root.builtinShown
                        onClicked: root.knowledgeChoice = "personal"
                    }
                }

                ColumnLayout {
                    visible: root.builtinShown
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    spacing: 10
                    UiSearchField {
                        id: builtinSearch
                        objectName: "builtinSearchField"
                        Layout.preferredWidth: Math.max(220, Math.min(360, root.width - 40))
                        placeholderText: "Yöntemlerde ara..."
                    }
                    Text {
                        Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        text: "Bu yöntemler Yaver'in kendi paketinden gelir ve her kurulumda aynıdır. Sizin kullanımınızdan öğrenilenler ayrı listede tutulur."
                        color: theme.textSecondary; font.pixelSize: 12
                    }
                    ListView {
                        objectName: "builtinMethodList"
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        clip: true
                        spacing: 10
                        boundsBehavior: Flickable.StopAtBounds
                        // Only what is on the screen is built: an old computer opens the page at once.
                        model: {
                            var q = builtinSearch.text.trim().toLocaleLowerCase(Qt.locale("tr_TR"))
                            return q.length === 0 ? root.builtinModel : root.builtinModel.filter(m => (m.title + " " + m.what + " " + m.group).toLocaleLowerCase(Qt.locale("tr_TR")).indexOf(q) >= 0)
                        }
                        delegate: SurfaceCard {
                            id: method
                            required property var modelData
                            width: ListView.view.width - 10
                            implicitHeight: methodCol.implicitHeight + 28
                            ColumnLayout {
                                id: methodCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                                spacing: 6
                                Text { Layout.fillWidth: true; text: method.modelData.title; color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                Text { Layout.fillWidth: true; text: method.modelData.what; color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                Repeater {
                                    model: method.modelData.steps
                                    delegate: Text {
                                        required property int index
                                        required property string modelData
                                        Layout.fillWidth: true
                                        text: (index + 1) + ". " + modelData.replace(/`/g, "")
                                        color: theme.text; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                }
                                Text { Layout.fillWidth: true; text: "Nasıl denetler: " + method.modelData.check; color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                Text { Layout.fillWidth: true; text: method.modelData.group + " · " + method.modelData.tested; color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                            }
                        }
                    }
                }

                Flow {
                    visible: !root.builtinShown
                    Layout.fillWidth: true
                    spacing: 8

                    UiSearchField {
                        objectName: "lessonSearchField"
                        width: Math.max(220, Math.min(360, root.width - 40))
                        placeholderText: "Öğrenilen bilgi, yöntem veya konu ara..."
                        onTextChanged: if (lrn) lrn.setSearchQuery(text)
                    }

                    TabAction { text: "Tümü"; selected: lrn && lrn.lessonFilter === "all"; onClicked: if (lrn) lrn.setLessonFilter("all") }
                    TabAction { text: "Etkin"; selected: lrn && lrn.lessonFilter === "active"; onClicked: if (lrn) lrn.setLessonFilter("active") }
                    TabAction { text: "Bekleyen"; selected: lrn && lrn.lessonFilter === "candidate"; onClicked: if (lrn) lrn.setLessonFilter("candidate") }
                    TabAction { text: "Korunan / Sabitli"; selected: lrn && lrn.lessonFilter === "pinned"; onClicked: if (lrn) lrn.setLessonFilter("pinned") }
                    TabAction { objectName: "filterStaleBtn"; text: root.countLabel("Eskiyen", root.cnt.lessons_stale); selected: lrn && lrn.lessonFilter === "stale"; onClicked: if (lrn) lrn.setLessonFilter("stale") }
                    TabAction { objectName: "filterArchivedBtn"; text: "Arşiv"; selected: lrn && lrn.lessonFilter === "archived"; onClicked: if (lrn) lrn.setLessonFilter("archived") }
                    TabAction { objectName: "filterQuarantinedBtn"; text: root.countLabel("Engellenen", root.cnt.lessons_quarantined); selected: lrn && lrn.lessonFilter === "quarantined"; onClicked: if (lrn) lrn.setLessonFilter("quarantined") }
                }

                // Seçici temizlik ve arşivleme şeridi
                SurfaceCard {
                    id: cleanupCard
                    visible: !root.builtinShown
                    objectName: "lessonCleanupCard"
                    Layout.fillWidth: true
                    implicitHeight: cleanupCol.implicitHeight + 20
                    color: theme.surfaceAlt
                    border.color: theme.borderSubtle
                    readonly property var plan: lrn && lrn.cleanupPreview ? lrn.cleanupPreview : ({})

                    ColumnLayout {
                        id: cleanupCol
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                        spacing: 8
                        Flow {
                            Layout.fillWidth: true
                            spacing: 8
                            Text {
                                width: Math.min(parent.width, Math.max(240, parent.width - 300))
                                text: "Kayıtları güvenle yönetin: Korunan, sabitli ve zorunlu temel kayıtlar otomatik temizlikten etkilenmez."
                                color: theme.textSecondary
                                font.pixelSize: 12
                                wrapMode: Text.WordWrap
                                textFormat: Text.PlainText
                            }
                            ActionButton {
                                objectName: "previewCleanupBtn"
                                compact: true
                                text: "Temizliği önizle"
                                onClicked: if (lrn) lrn.previewCleanup()
                            }
                            ActionButton {
                                objectName: "archiveAllLessonsBtn"
                                compact: true
                                quiet: true
                                tone: "danger"
                                text: "Korumasızları arşivle"
                                onClicked: root.requestConfirm(
                                    "archive_all_lessons",
                                    "",
                                    "Korumasız kayıtları arşivle",
                                    "Zorunlu, korunan ve sabitli kayıtlar dışındaki tüm kayıtlar yedek alındıktan sonra Arşiv'e taşınacak.",
                                    false
                                )
                            }
                        }

                        Repeater {
                            model: (cleanupCard.plan && cleanupCard.plan.lessons) ? cleanupCard.plan.lessons : []
                            delegate: Text {
                                required property var modelData
                                Layout.fillWidth: true
                                text: "• " + String(modelData.title || "") + " — " + String(modelData.reason || "")
                                color: theme.muted
                                font.pixelSize: 11
                                wrapMode: Text.WordWrap
                                textFormat: Text.PlainText
                            }
                        }

                        RowLayout {
                            visible: Boolean(cleanupCard.plan && ((cleanupCard.plan.lessonCount || 0) + (cleanupCard.plan.episodeCount || 0)) > 0)
                            spacing: 8
                            ActionButton {
                                objectName: "applyCleanupBtn"
                                compact: true
                                primary: true
                                text: "Yedek al ve uygula"
                                onClicked: if (lrn) lrn.applyCleanup()
                            }
                        }
                    }
                }

                UiScrollView {
                    id: lessonsScroll
                    visible: !root.builtinShown
                    objectName: "lessonsScrollView"
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    contentWidth: availableWidth

                    ColumnLayout {
                        width: Math.max(0, lessonsScroll.availableWidth - 10)
                        spacing: 12

                        EmptyState {
                            visible: root.lessonsModel.length === 0
                            Layout.fillWidth: true
                            Layout.topMargin: 36
                            glyph: "bulb"
                            text: root.personalCount === 0 ? "Bu bilgisayarda henüz öğrenilmiş bir şey yok; Yaver çalıştıkça burada görünür." : "Bu filtrede gösterilecek öğrenme kaydı bulunamadı."
                        }

                        Repeater {
                            model: root.lessonsModel
                            delegate: SurfaceCard {
                                id: lessonCard
                                required property var modelData
                                objectName: "lessonCard_" + String(modelData.id || "")
                                Layout.fillWidth: true
                                implicitHeight: lesCol.implicitHeight + 32
                                border.color: modelData.status === "quarantined"
                                    ? theme.dangerBorder
                                    : (modelData.is_unverified ? theme.warning : theme.border)

                                readonly property string protTier: root.lessonProtectionTier(modelData)
                                readonly property bool isProtected: protTier === "protected" || Boolean(modelData.protected)
                                readonly property bool isPinned: protTier === "pinned" || Boolean(modelData.pinned)
                                readonly property bool deleteBlocked: root.lessonPermanentDeleteBlocked(modelData)

                                ColumnLayout {
                                    id: lesCol
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
                                    spacing: 10

                                    // Başlık + Durum Rozeti + Koruma Durumu Rozeti
                                    Flow {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        Text {
                                            width: Math.min(parent.width, Math.max(200, parent.width - 230))
                                            text: String(modelData.display_title_tr || modelData.title_tr || "Öğrenilen bilgi")
                                            color: theme.text
                                            font.pixelSize: 15
                                            font.weight: Font.DemiBold
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                        // Koruma durumu rozeti (Zorunlu temel / Korunan / Sabitli / Temizlenebilir)
                                        Rectangle {
                                            objectName: "lessonProtectionBadge_" + String(modelData.id || "")
                                            implicitWidth: protLbl.implicitWidth + 14
                                            implicitHeight: 24
                                            radius: 9
                                            readonly property color pc: root.lessonProtectionColor(modelData)
                                            color: Qt.rgba(pc.r, pc.g, pc.b, 0.14)
                                            border.width: 1
                                            border.color: Qt.rgba(pc.r, pc.g, pc.b, 0.44)
                                            Text {
                                                id: protLbl
                                                anchors.centerIn: parent
                                                text: root.lessonProtectionLabel(modelData)
                                                color: parent.pc
                                                font.pixelSize: 11
                                                font.weight: Font.DemiBold
                                                textFormat: Text.PlainText
                                            }
                                        }
                                        // Etkinlik / durum rozeti
                                        Rectangle {
                                            implicitWidth: stLbl.implicitWidth + 14
                                            implicitHeight: 24
                                            radius: 9
                                            readonly property color t: root.statusTone(modelData.status)
                                            color: Qt.rgba(t.r, t.g, t.b, 0.16)
                                            border.width: 1
                                            border.color: Qt.rgba(t.r, t.g, t.b, 0.45)
                                            Text {
                                                id: stLbl
                                                anchors.centerIn: parent
                                                text: root.statusLabel(modelData.status)
                                                color: parent.t
                                                font.pixelSize: 11
                                                font.weight: Font.DemiBold
                                                textFormat: Text.PlainText
                                            }
                                        }
                                    }

                                    // Sade Türkçe özet: Ne öğrendi, ne işe yarıyor, ne zaman kullanacak, faydalı oldu mu, son kullanım
                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 5
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Ne öğrendi: " + String(modelData.what_learned_tr || modelData.lesson_tr || "—")
                                            color: theme.text
                                            font.pixelSize: 13
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Bu bilgi ne işe yarıyor: " + String(modelData.benefit_tr || modelData.why_learned_tr || "Benzer işlemlerde daha hızlı ve hatasız sonuca ulaşmaya yardımcı olur.")
                                            color: theme.textSecondary
                                            font.pixelSize: 12
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Ne zaman kullanacak: " + String(modelData.when_used_tr || modelData.how_used_tr || "Aynı tür görevlerde otomatik yol gösterici olarak.")
                                            color: modelData.is_unverified ? theme.warning : theme.accentSoft
                                            font.pixelSize: 12
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Gerçekten faydalı oldu mu: " + String(modelData.usefulness_tr || modelData.usage_summary_tr || modelData.confidence_meaning_tr || "Henüz yeterli kullanım ölçümü yok.")
                                            color: modelData.is_stale ? theme.warning : theme.textSecondary
                                            font.pixelSize: 12
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Son kullanım: " + String(modelData.last_used_tr || modelData.updated_tr || "Henüz kullanılmadı")
                                            color: theme.muted
                                            font.pixelSize: 11
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                    }

                                    Text {
                                        visible: Boolean(modelData.quarantine_reason_plain_tr || modelData.quarantine_reason)
                                        Layout.fillWidth: true
                                        text: "Engellenme nedeni: " + String(modelData.quarantine_reason_plain_tr || modelData.quarantine_reason || "")
                                        color: theme.danger
                                        font.pixelSize: 12
                                        wrapMode: Text.WordWrap
                                        textFormat: Text.PlainText
                                    }

                                    // Eylemler — TEK açma/kapatma kontrolü (PillSwitch tekrarını kaldırdık!)
                                    Flow {
                                        Layout.fillWidth: true
                                        spacing: 8

                                        ActionButton {
                                            objectName: "inspectLessonBtn_" + String(modelData.id || "")
                                            compact: true
                                            quiet: true
                                            text: root.expandedLessonId === modelData.id ? "Ayrıntıları gizle" : "Ayrıntıları incele"
                                            onClicked: root.expandedLessonId = (root.expandedLessonId === modelData.id ? "" : String(modelData.id || ""))
                                        }

                                        ActionButton {
                                            objectName: "protectLessonBtn_" + String(modelData.id || "")
                                            visible: modelData.status !== "quarantined" && lessonCard.protTier !== "core"
                                            compact: true
                                            quiet: !lessonCard.isProtected
                                            text: lessonCard.isProtected ? "Korumayı kaldır" : "Koru"
                                            onClicked: root.callProtectLesson(modelData.id, !lessonCard.isProtected)
                                        }

                                        ActionButton {
                                            objectName: "pinLessonBtn_" + String(modelData.id || "")
                                            visible: modelData.status !== "quarantined" && lessonCard.protTier !== "core"
                                            compact: true
                                            quiet: !lessonCard.isPinned
                                            text: lessonCard.isPinned ? "Sabitlemeyi kaldır" : "Sabitle"
                                            onClicked: root.callPinLesson(modelData.id, !lessonCard.isPinned)
                                        }

                                        // TEKİL açma/kapatma kontrolü (eski çift ActionButton + PillSwitch tekile indirildi)
                                        ActionButton {
                                            objectName: "toggleLessonBtn_" + String(modelData.id || "")
                                            visible: modelData.status === "active" || modelData.status === "disabled" || modelData.status === "candidate"
                                            compact: true
                                            quiet: modelData.status === "active"
                                            primary: modelData.status === "candidate"
                                            text: modelData.status === "active" ? "Devre dışı bırak" : "Etkinleştir"
                                            onClicked: {
                                                if (!lrn) return
                                                if (modelData.status === "candidate")
                                                    lrn.setLessonStatus(modelData.id, "active")
                                                else
                                                    lrn.toggleLessonEnabled(modelData.id, modelData.status !== "active")
                                            }
                                        }

                                        ActionButton {
                                            objectName: "editLessonBtn_" + String(modelData.id || "")
                                            visible: modelData.status !== "quarantined" && lessonCard.protTier !== "core"
                                            compact: true
                                            quiet: true
                                            text: "Düzenle"
                                            onClicked: root.openEditLesson(modelData)
                                        }

                                        ActionButton {
                                            objectName: "archiveLessonBtn_" + String(modelData.id || "")
                                            visible: modelData.status !== "quarantined" && lessonCard.protTier !== "core"
                                            compact: true
                                            quiet: true
                                            text: (modelData.status === "archived" || modelData.status === "deprecated") ? "Arşivden çıkar" : "Arşivle"
                                            onClicked: {
                                                if (!lrn) return
                                                if (modelData.status === "archived" || modelData.status === "deprecated")
                                                    lrn.reactivateLesson(modelData.id)
                                                else
                                                    root.callArchiveLesson(modelData.id)
                                            }
                                        }

                                        ActionButton {
                                            objectName: "deleteLessonBtn_" + String(modelData.id || "")
                                            compact: true
                                            tone: "danger"
                                            enabled: !lessonCard.deleteBlocked
                                            text: "Kalıcı kaldır"
                                            onClicked: root.requestConfirm(
                                                "delete_lesson",
                                                String(modelData.id || ""),
                                                "Kaydı kalıcı olarak kaldır",
                                                "Bu kayıt kalıcı olarak kaldırılacak ve otomatik olarak geri dönmeyecek. İşlemden önce yerel kurtarma yedeği saklanır.",
                                                true
                                            )
                                        }
                                    }

                                    // Zorunlu / sabitli / korunan kayıtlarda pasif silme gerekçesi
                                    Text {
                                        objectName: "deleteBlockedReason_" + String(modelData.id || "")
                                        visible: lessonCard.deleteBlocked
                                        Layout.fillWidth: true
                                        text: root.lessonDeleteBlockReason(modelData)
                                        color: theme.muted
                                        font.pixelSize: 11
                                        wrapMode: Text.WordWrap
                                        textFormat: Text.PlainText
                                    }

                                    // Açılır teknik çekmece: güven puanı, token istatistikleri, kaynak ayrıntıları, yöntem geçmişi
                                    Rectangle {
                                        objectName: "lessonTechDrawer_" + String(modelData.id || "")
                                        visible: root.expandedLessonId === modelData.id
                                        Layout.fillWidth: true
                                        implicitHeight: lesDetailCol.implicitHeight + 20
                                        clip: true
                                        radius: 8
                                        color: theme.codeBg
                                        border.width: 1
                                        border.color: theme.borderSubtle

                                        ColumnLayout {
                                            id: lesDetailCol
                                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                            spacing: 6

                                            Text {
                                                Layout.fillWidth: true
                                                text: "Güven puanı: %" + String(modelData.confidence_pct || 0)
                                                    + " · Kaynak: " + String(modelData.provider_tr || "Yerel")
                                                    + " · Güncellik: %" + String(modelData.decay_pct || 0)
                                                    + " · Güncelleme: " + String(modelData.updated_tr || "—")
                                                color: theme.accentSoft
                                                font.pixelSize: 11
                                                font.weight: Font.Medium
                                                wrapMode: Text.WordWrap
                                                textFormat: Text.PlainText
                                            }

                                            Text {
                                                visible: Boolean(modelData.token_stats_tr)
                                                Layout.fillWidth: true
                                                text: "Token istatistikleri: " + String(modelData.token_stats_tr || "")
                                                color: theme.textSecondary
                                                font.pixelSize: 11
                                                wrapMode: Text.WordWrap
                                                textFormat: Text.PlainText
                                            }

                                            Text {
                                                visible: Boolean(modelData.usage_tasks && modelData.usage_tasks.length > 0)
                                                Layout.fillWidth: true
                                                text: "Yöntem geçmişi ve token kullanımı:"
                                                color: theme.text
                                                font.pixelSize: 11
                                                font.weight: Font.DemiBold
                                                textFormat: Text.PlainText
                                            }

                                            Repeater {
                                                model: modelData.usage_tasks || []
                                                delegate: Text {
                                                    required property var modelData
                                                    Layout.fillWidth: true
                                                    text: "• " + String(modelData.goal_tr || "Görev")
                                                        + " · " + String(modelData.outcome_tr || "")
                                                        + " · Süre: " + String(modelData.duration_tr || "—")
                                                        + " · Token: " + String(modelData.tokens_tr || "—")
                                                        + " · " + String(modelData.created_tr || "")
                                                    color: theme.textSecondary
                                                    font.pixelSize: 11
                                                    wrapMode: Text.WordWrap
                                                    textFormat: Text.PlainText
                                                }
                                            }

                                            Rectangle {
                                                visible: Boolean(modelData.technical_details_tr)
                                                Layout.fillWidth: true
                                                height: 1
                                                color: theme.borderSubtle
                                            }

                                            Text {
                                                visible: Boolean(modelData.technical_details_tr)
                                                Layout.fillWidth: true
                                                text: String(modelData.technical_details_tr || "")
                                                color: theme.textSecondary
                                                font.family: "monospace"
                                                font.pixelSize: 11
                                                wrapMode: Text.WordWrap
                                                textFormat: Text.PlainText
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // =================================================================
            // ANA SEKME 2: BECERİLER (6 Kategori Grubunda Gösterim)
            // =================================================================
            Loader {
                Layout.fillWidth: true
                Layout.fillHeight: true
                active: root.activeTab === 2 && !root.advancedDetailsOpen
                sourceComponent: UiScrollView {
                    id: skillsScroll
                    objectName: "skillsScrollView"
                    contentWidth: availableWidth

                    ColumnLayout {
                        width: Math.max(0, skillsScroll.availableWidth - 10)
                        spacing: 12

                        // Arama, ortam bilgisi ve 6 kategori filtresi
                        SurfaceCard {
                            objectName: "skillsHeaderCard"
                            Layout.fillWidth: true
                            implicitHeight: skHeadCol.implicitHeight + 28

                            ColumnLayout {
                                id: skHeadCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                                spacing: 10

                                Flow {
                                    Layout.fillWidth: true
                                    spacing: 10
                                    Text {
                                        width: Math.min(parent.width, Math.max(220, parent.width - 210))
                                        text: "Yaver'in kullandığı beceriler 6 ana kategoride düzenlenir. Zorunlu temel ve korunan beceriler silinemez; yalnızca etkinleştirilebilir veya kapatılabilir."
                                        color: theme.textSecondary
                                        font.pixelSize: 12
                                        wrapMode: Text.WordWrap
                                        textFormat: Text.PlainText
                                    }
                                    Rectangle {
                                        implicitWidth: envVerTxt.implicitWidth + 16
                                        implicitHeight: 24
                                        radius: 9
                                        readonly property bool isVer: Boolean(root.envSummary && root.envSummary.verified_on_current_os)
                                        readonly property color tc: isVer ? theme.success : theme.accent
                                        color: Qt.rgba(tc.r, tc.g, tc.b, 0.14)
                                        border.width: 1
                                        border.color: Qt.rgba(tc.r, tc.g, tc.b, 0.40)
                                        Text {
                                            id: envVerTxt
                                            anchors.centerIn: parent
                                            text: String((root.envSummary && root.envSummary.verification_badge_tr) || "6 Beceri Kategorisi")
                                            color: parent.tc
                                            font.pixelSize: 11
                                            font.weight: Font.DemiBold
                                            textFormat: Text.PlainText
                                        }
                                    }
                                }

                                UiSearchField {
                                    objectName: "skillsSearchField"
                                    Layout.fillWidth: true
                                    placeholderText: "Becerilerde ara (ör. dosya, tarayıcı, haber, sistem, yedek)..."
                                    text: lrn ? String(lrn.skillSearchQuery || "") : ""
                                    onTextEdited: if (lrn) lrn.setSkillSearchQuery(text)
                                }

                                Flow {
                                    objectName: "skillCategoryFilterFlow"
                                    Layout.fillWidth: true
                                    spacing: 6

                                    TabAction {
                                        objectName: "skillCat_all"
                                        text: "Tüm kategoriler"
                                        selected: root.selectedSkillCategoryKey === "all"
                                        onClicked: root.selectedSkillCategoryKey = "all"
                                    }

                                    Repeater {
                                        model: root.skillCategoryGroups
                                        delegate: TabAction {
                                            required property var modelData
                                            objectName: "skillCat_" + String(modelData.category_key || "")
                                            text: String(modelData.category_label_tr || "") + " (" + String((modelData.items || []).length) + ")"
                                            selected: root.selectedSkillCategoryKey === String(modelData.category_key || "")
                                            onClicked: root.selectedSkillCategoryKey = String(modelData.category_key || "")
                                        }
                                    }
                                }
                            }
                        }

                        // 6 kategori grubu
                        Repeater {
                            objectName: "skillCategoryGroupsRepeater"
                            model: root.visibleSkillCategoryGroups
                            delegate: SurfaceCard {
                                id: skillGroupCard
                                required property var modelData
                                objectName: "skillCategoryGroup_" + String(modelData.category_key || "")
                                Layout.fillWidth: true
                                implicitHeight: catGroupCol.implicitHeight + 28
                                readonly property var groupItems: modelData.items || []

                                ColumnLayout {
                                    id: catGroupCol
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                                    spacing: 10

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        Text {
                                            objectName: "skillCategoryTitle_" + String(modelData.category_key || "")
                                            Layout.fillWidth: true
                                            text: String(modelData.category_label_tr || "Beceri Grubu")
                                            color: theme.text
                                            font.pixelSize: 15
                                            font.weight: Font.DemiBold
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                        Text {
                                            text: String(skillGroupCard.groupItems.length) + " beceri"
                                            color: theme.muted
                                            font.pixelSize: 11
                                            textFormat: Text.PlainText
                                        }
                                    }

                                    Text {
                                        visible: skillGroupCard.groupItems.length === 0
                                        Layout.fillWidth: true
                                        text: "Bu kategoride mevcut filtreye uyan beceri yok."
                                        color: theme.muted
                                        font.pixelSize: 12
                                        wrapMode: Text.WordWrap
                                        textFormat: Text.PlainText
                                    }

                                    Repeater {
                                        model: skillGroupCard.groupItems
                                        delegate: Rectangle {
                                            id: skillItemCard
                                            required property var modelData
                                            readonly property string skId: String(modelData.id || modelData.slug || "")
                                            readonly property string protTier: String(modelData.protection_tier || (modelData.is_bundled ? "core" : "personal")).toLowerCase()
                                            readonly property bool canDeleteSkill: Boolean(modelData.can_delete) && protTier !== "core" && protTier !== "mandatory" && protTier !== "protected" && !Boolean(modelData.is_bundled)
                                            readonly property bool isSkillEnabled: (typeof modelData.enabled === "boolean") ? modelData.enabled : (modelData.status === "active")

                                            objectName: "skillCard_" + skId
                                            Layout.fillWidth: true
                                            implicitHeight: skItemCol.implicitHeight + 24
                                            radius: 12
                                            color: theme.surfaceAlt
                                            border.width: 1
                                            border.color: isSkillEnabled ? theme.border : theme.borderSubtle

                                            ColumnLayout {
                                                id: skItemCol
                                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                                                spacing: 8

                                                RowLayout {
                                                    Layout.fillWidth: true
                                                    spacing: 8

                                                    ColumnLayout {
                                                        Layout.fillWidth: true
                                                        spacing: 3
                                                        Text {
                                                            Layout.fillWidth: true
                                                            text: String(modelData.name || modelData.title_tr || "Beceri")
                                                            color: theme.text
                                                            font.pixelSize: 14
                                                            font.weight: Font.DemiBold
                                                            wrapMode: Text.WordWrap
                                                            textFormat: Text.PlainText
                                                        }
                                                    }

                                                    Rectangle {
                                                        implicitWidth: skProtLbl.implicitWidth + 12
                                                        implicitHeight: 22
                                                        radius: 8
                                                        readonly property color ptc: skillItemCard.protTier === "core"
                                                            ? theme.info
                                                            : (skillItemCard.protTier === "protected" ? theme.success : theme.accent)
                                                        color: Qt.rgba(ptc.r, ptc.g, ptc.b, 0.14)
                                                        border.width: 1
                                                        border.color: Qt.rgba(ptc.r, ptc.g, ptc.b, 0.38)
                                                        Text {
                                                            id: skProtLbl
                                                            anchors.centerIn: parent
                                                            text: String(modelData.protection_label_tr || (skillItemCard.protTier === "core" ? "Zorunlu temel" : (skillItemCard.protTier === "protected" ? "Korunan" : "Kişisel")))
                                                            color: parent.ptc
                                                            font.pixelSize: 11
                                                            font.weight: Font.DemiBold
                                                            textFormat: Text.PlainText
                                                        }
                                                    }

                                                    PillSwitch {
                                                        objectName: "skillToggle_" + skillItemCard.skId
                                                        checked: skillItemCard.isSkillEnabled
                                                        enabled: modelData.integrity_ok !== false
                                                        onToggled: if (lrn) lrn.setSkillEnabled(skillItemCard.skId, checked)
                                                    }
                                                }

                                                // Ne yaptığı
                                                Text {
                                                    Layout.fillWidth: true
                                                    text: String(modelData.plain_summary_tr || modelData.description_tr || "Bu beceri günlük işlemlerinizi hızlandırır.")
                                                    color: theme.textSecondary
                                                    font.pixelSize: 12
                                                    wrapMode: Text.WordWrap
                                                    textFormat: Text.PlainText
                                                }

                                                // Örnek kullanıcı komutu
                                                Rectangle {
                                                    visible: Boolean(modelData.example_command_tr)
                                                    Layout.fillWidth: true
                                                    implicitHeight: exCmdTxt.implicitHeight + 14
                                                    radius: 8
                                                    color: theme.codeBg
                                                    border.width: 1
                                                    border.color: theme.borderSubtle
                                                    Text {
                                                        id: exCmdTxt
                                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 7 }
                                                        text: "Örnek komut: " + String(modelData.example_command_tr || "")
                                                        color: theme.accentSoft
                                                        font.pixelSize: 12
                                                        wrapMode: Text.WordWrap
                                                        textFormat: Text.PlainText
                                                    }
                                                }

                                                // Alt eylemler (zorunlu/korunan becerilerde silme düğmesi YOK!)
                                                Flow {
                                                    Layout.fillWidth: true
                                                    spacing: 8

                                                    ActionButton {
                                                        visible: Boolean(modelData.technical_details_tr || modelData.content_md)
                                                        compact: true
                                                        quiet: true
                                                        text: root.expandedSkillId === skillItemCard.skId ? "Ayrıntıları gizle" : "Ayrıntıları incele"
                                                        onClicked: root.expandedSkillId = (root.expandedSkillId === skillItemCard.skId ? "" : skillItemCard.skId)
                                                    }

                                                    ActionButton {
                                                        visible: Boolean(modelData.is_evolved)
                                                        compact: true
                                                        quiet: true
                                                        text: "Varsayılana dön"
                                                        onClicked: root.requestConfirm(
                                                            "reset_bundled_skill",
                                                            skillItemCard.skId,
                                                            "Hazır beceriyi varsayılana döndür",
                                                            "Bu beceri üzerindeki deneyim geliştirmesi kaldırılıp uygulamayla gelen özgün sürüme dönülecek.",
                                                            false
                                                        )
                                                    }

                                                    ActionButton {
                                                        objectName: "approveSkillBtn_" + skillItemCard.skId
                                                        visible: modelData.status === "candidate" && modelData.integrity_ok !== false
                                                        compact: true
                                                        accentFill: true
                                                        consent: true
                                                        text: "Beceriyi Onayla"
                                                        onClicked: root.requestConfirm(
                                                            "approve_skill",
                                                            skillItemCard.skId,
                                                            "Öğrenilmiş beceriyi etkinleştir",
                                                            "Bu beceri yol gösterici rehber olarak etkinleştirilecek. Güvenlik ve onay kurallarını değiştiremez.",
                                                            false
                                                        )
                                                    }

                                                    ActionButton {
                                                        objectName: "deleteSkillBtn_" + skillItemCard.skId
                                                        visible: skillItemCard.canDeleteSkill
                                                        compact: true
                                                        tone: "danger"
                                                        text: "Sil"
                                                        onClicked: root.requestConfirm(
                                                            "delete_skill",
                                                            skillItemCard.skId,
                                                            "Kişisel beceriyi kaldır",
                                                            "Bu kişisel beceri kalıcı olarak kaldırılacak. Öncesinde yerel kurtarma yedeği saklanır.",
                                                            true
                                                        )
                                                    }
                                                }

                                                Rectangle {
                                                    visible: root.expandedSkillId === skillItemCard.skId
                                                    Layout.fillWidth: true
                                                    implicitHeight: skTechCol.implicitHeight + 16
                                                    clip: true
                                                    radius: 8
                                                    color: theme.codeBg
                                                    border.width: 1
                                                    border.color: theme.borderSubtle
                                                    ColumnLayout {
                                                        id: skTechCol
                                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                                        spacing: 6
                                                        Text {
                                                            visible: Boolean(modelData.technical_details_tr)
                                                            Layout.fillWidth: true
                                                            text: String(modelData.technical_details_tr || "")
                                                            color: theme.accentSoft
                                                            font.family: "monospace"
                                                            font.pixelSize: 11
                                                            wrapMode: Text.WordWrap
                                                            textFormat: Text.PlainText
                                                        }
                                                        Text {
                                                            visible: Boolean(modelData.content_md)
                                                            Layout.fillWidth: true
                                                            text: String(modelData.content_md || "")
                                                            color: theme.textSecondary
                                                            font.family: "monospace"
                                                            font.pixelSize: 11
                                                            wrapMode: Text.WordWrap
                                                            textFormat: Text.PlainText
                                                        }
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // =================================================================
            // GELİŞMİŞ AYRINTILAR (Deneyimler, Profiller, Öneriler ve Araştırma)
            // =================================================================
            ColumnLayout {
                objectName: "learningAdvancedPanel"
                Layout.fillWidth: true
                Layout.fillHeight: true
                spacing: 12

                SurfaceCard {
                    Layout.fillWidth: true
                    implicitHeight: advHeaderCol.implicitHeight + 24
                    color: theme.surfaceAlt
                    border.color: theme.accentBorder

                    ColumnLayout {
                        id: advHeaderCol
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                        spacing: 8

                        RowLayout {
                            Layout.fillWidth: true
                            Text {
                                Layout.fillWidth: true
                                text: "Gelişmiş Ayrıntılar"
                                color: theme.text
                                font.pixelSize: 15
                                font.weight: Font.DemiBold
                                textFormat: Text.PlainText
                            }
                            ActionButton {
                                compact: true
                                quiet: true
                                text: "Ana sekmelere dön"
                                onClicked: root.advancedDetailsOpen = false
                            }
                        }

                        Flow {
                            Layout.fillWidth: true
                            spacing: 8
                            TabAction {
                                objectName: "tabLearningExperiences"
                                text: root.countLabel("Deneyimler", root.cnt.episodes)
                                selected: root.advancedSubTab === 0
                                onClicked: root.advancedSubTab = 0
                            }
                            TabAction {
                                objectName: "tabLearningProfiles"
                                text: root.countLabel("Profiller", root.cnt.profiles_total)
                                selected: root.advancedSubTab === 1
                                onClicked: root.advancedSubTab = 1
                            }
                            TabAction {
                                objectName: "tabLearningProposals"
                                text: root.countLabel("Geliştirme Önerileri ve Araştırma", root.cnt.proposals_awaiting)
                                selected: root.advancedSubTab === 2
                                onClicked: root.advancedSubTab = 2
                            }
                        }
                    }
                }

                StackLayout {
                    Layout.fillWidth: true
                    Layout.fillHeight: true
                    currentIndex: root.advancedSubTab

                    // --- GELİŞMİŞ 0: DENEYİMLER ---
                    UiScrollView {
                        id: episodesScroll
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        contentWidth: availableWidth
                        ColumnLayout {
                            width: Math.max(0, episodesScroll.availableWidth - 10)
                            spacing: 12

                            EmptyState {
                                visible: root.episodesModel.length === 0
                                Layout.fillWidth: true
                                Layout.topMargin: 32
                                glyph: "logs"
                                text: "Henüz kaydedilmiş görev deneyimi yok."
                            }

                            Repeater {
                                model: root.episodesModel
                                delegate: SurfaceCard {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    implicitHeight: epCol.implicitHeight + 30
                                    ColumnLayout {
                                        id: epCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 15 }
                                        spacing: 8
                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 10
                                            Text {
                                                Layout.fillWidth: true
                                                text: String(modelData.goal_display_tr || modelData.goal_signature || "Görev")
                                                color: theme.text
                                                font.pixelSize: 14
                                                font.weight: Font.DemiBold
                                                wrapMode: Text.WordWrap
                                                textFormat: Text.PlainText
                                            }
                                            Rectangle {
                                                implicitWidth: epPill.implicitWidth + 14
                                                implicitHeight: 22
                                                radius: 9
                                                readonly property color pillTone: root.outcomeTone(modelData.outcome_class)
                                                color: Qt.rgba(pillTone.r, pillTone.g, pillTone.b, 0.16)
                                                border.width: 1
                                                border.color: Qt.rgba(pillTone.r, pillTone.g, pillTone.b, 0.45)
                                                Text { id: epPill; anchors.centerIn: parent; text: root.outcomeLabel(modelData.outcome_class); color: parent.pillTone; font.pixelSize: 11; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                            }
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Kullanılan yöntem: " + String(modelData.method_summary_tr || "Doğrudan yanıt")
                                            color: theme.textSecondary
                                            font.pixelSize: 12
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                        Flow {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            Text {
                                                width: Math.min(parent.width, Math.max(200, parent.width - 210))
                                                text: String(modelData.provider_tr || "")
                                                    + " · Süre: " + String(modelData.duration_tr || "—")
                                                    + (modelData.user_corrected ? " · Düzeltmenizle güncellendi" : "")
                                                    + " · " + String(modelData.created_tr || "")
                                                color: theme.muted
                                                font.pixelSize: 11
                                                wrapMode: Text.WordWrap
                                                textFormat: Text.PlainText
                                            }
                                            ActionButton {
                                                compact: true
                                                quiet: true
                                                text: root.expandedEpisodeId === modelData.id ? "Ayrıntıyı gizle" : "Teknik ayrıntılar"
                                                onClicked: root.expandedEpisodeId = (root.expandedEpisodeId === modelData.id ? "" : String(modelData.id || ""))
                                            }
                                            ActionButton {
                                                compact: true
                                                tone: "danger"
                                                text: "Sil"
                                                onClicked: root.requestConfirm(
                                                    "delete_episode",
                                                    String(modelData.id || ""),
                                                    "Deneyim kaydını sil",
                                                    "Bu görev deneyimi kaydı kalıcı olarak silinecek.",
                                                    true
                                                )
                                            }
                                        }
                                        Rectangle {
                                            visible: root.expandedEpisodeId === modelData.id
                                            Layout.fillWidth: true
                                            implicitHeight: epTechTxt.implicitHeight + 16
                                            clip: true
                                            radius: 8
                                            color: theme.codeBg
                                            border.width: 1
                                            border.color: theme.borderSubtle
                                            Text {
                                                id: epTechTxt
                                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                                text: String(modelData.technical_details_tr || "")
                                                color: theme.textSecondary
                                                font.family: "monospace"
                                                font.pixelSize: 11
                                                wrapMode: Text.WordWrap
                                                textFormat: Text.PlainText
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // --- GELİŞMİŞ 1: TEKNİK VE DONANIM PROFİLLERİ (Bölüm 8 tekil profil sıfırlama dahil) ---
                    UiScrollView {
                        id: profilesScroll
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        contentWidth: availableWidth
                        ColumnLayout {
                            width: Math.max(0, profilesScroll.availableWidth - 10)
                            spacing: 14

                            RowLayout {
                                Layout.fillWidth: true
                                Text {
                                    Layout.fillWidth: true
                                    text: "Yeterli ölçüm toplanmadan erken normal davranış sonucu üretilmez. Bir donanım profili sapma nedeniyle duraklatılsa bile yalnızca o profil etkilenir; genel öğrenme çalışmaya devam eder."
                                    color: theme.muted
                                    font.pixelSize: 12
                                    wrapMode: Text.WordWrap
                                    textFormat: Text.PlainText
                                }
                                ActionButton {
                                    objectName: "profilesTechToggleBtn"
                                    compact: true
                                    quiet: true
                                    text: root.profilesTechExpanded ? "Teknik ayrıntıları gizle" : "Teknik ayrıntıları göster"
                                    onClicked: root.profilesTechExpanded = !root.profilesTechExpanded
                                }
                            }

                            GridLayout {
                                Layout.fillWidth: true
                                columns: root.width >= 900 ? 2 : 1
                                columnSpacing: 14
                                rowSpacing: 14

                                // Uygulama Hız Profilleri
                                SurfaceCard {
                                    Layout.fillWidth: true
                                    Layout.alignment: Qt.AlignTop
                                    implicitHeight: deskCol.implicitHeight + 34
                                    ColumnLayout {
                                        id: deskCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 17 }
                                        spacing: 12
                                        RowLayout {
                                            Layout.fillWidth: true
                                            Text { Layout.fillWidth: true; text: "Uygulama Hız Profilleri"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                            ActionButton {
                                                compact: true
                                                quiet: true
                                                text: "Tümünü Sıfırla"
                                                onClicked: root.requestConfirm("reset_desktop", "", "Uygulama hız profillerini sıfırla", "Eski ölçümler önce yedeğe alınır; Yaver yeni başlangıç ölçümüyle baştan öğrenir.", true)
                                            }
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Her uygulama için en hızlı ve en az ekran görüntüsü isteyen kontrol yöntemi önceliklendirilir; ekran izinleri ve onay sınırları değişmez."
                                            color: theme.muted
                                            font.pixelSize: 12
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                        EmptyState { visible: root.desktopProfilesModel.length === 0; Layout.fillWidth: true; glyph: "gauge"; text: "Henüz uygulama profili oluşmadı." }
                                        Repeater {
                                            model: root.desktopProfilesModel
                                            delegate: Rectangle {
                                                required property var modelData
                                                Layout.fillWidth: true
                                                implicitHeight: dpRow.implicitHeight + 16
                                                radius: 10
                                                color: theme.surfaceAlt
                                                border.width: 1
                                                border.color: theme.borderSubtle
                                                ColumnLayout {
                                                    id: dpRow
                                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                                    spacing: 4
                                                    RowLayout {
                                                        Layout.fillWidth: true
                                                        Text { Layout.fillWidth: true; text: String(modelData.app_label_tr || modelData.app_id) + " · " + String(modelData.action_label_tr || modelData.action_kind); color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                                        Text {
                                                            text: String(modelData.badge_tr || "Öğrenme devam ediyor")
                                                            color: modelData.ready ? theme.accent : theme.warning
                                                            font.pixelSize: 12
                                                            font.weight: Font.DemiBold
                                                            textFormat: Text.PlainText
                                                        }
                                                    }
                                                    Text { Layout.fillWidth: true; text: String(modelData.summary_tr || ""); color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                                    Text { visible: root.profilesTechExpanded; Layout.fillWidth: true; text: String(modelData.technical_details_tr || ""); color: theme.muted; font.family: "monospace"; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                                }
                                            }
                                        }
                                    }
                                }

                                // Sistemin Normal Davranışı (Donanım Profilleri + Tekil Sıfırlama)
                                SurfaceCard {
                                    Layout.fillWidth: true
                                    Layout.alignment: Qt.AlignTop
                                    implicitHeight: guardCol.implicitHeight + 34
                                    ColumnLayout {
                                        id: guardCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 17 }
                                        spacing: 12
                                        RowLayout {
                                            Layout.fillWidth: true
                                            Text { Layout.fillWidth: true; text: "Donanım ve Normal Davranış Profilleri"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                            ActionButton {
                                                compact: true
                                                quiet: true
                                                text: "Tümünü Sıfırla"
                                                onClicked: root.requestConfirm("reset_guardian", "", "Tüm donanım profillerini sıfırla", "İş yüküne göre öğrenilmiş tüm normal sıcaklık ve kaynak aralıkları yedek alınarak sıfırlanacak.", true)
                                            }
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Tamamen cihazınızda yerel hesaplanır. Kritik sıcaklık tavanları, güvenlik kuralları ve izinler asla gevşetilmez."
                                            color: theme.muted
                                            font.pixelSize: 12
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                        EmptyState { visible: root.guardianProfilesModel.length === 0; Layout.fillWidth: true; glyph: "shield"; text: "Henüz normal davranış profili oluşmadı." }
                                        Repeater {
                                            model: root.guardianProfilesModel
                                            delegate: Rectangle {
                                                required property var modelData
                                                Layout.fillWidth: true
                                                implicitHeight: gpRow.implicitHeight + 18
                                                radius: 10
                                                color: theme.surfaceAlt
                                                border.width: 1
                                                border.color: modelData.drift_flagged ? theme.warning : theme.borderSubtle
                                                ColumnLayout {
                                                    id: gpRow
                                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                                    spacing: 5
                                                    Flow {
                                                        Layout.fillWidth: true
                                                        spacing: 8
                                                        Text {
                                                            width: Math.min(parent.width, Math.max(180, parent.width - 170))
                                                            text: String(modelData.metric_label_tr || modelData.metric_key) + " · " + String(modelData.workload_label_tr || modelData.workload_mode)
                                                            color: theme.text
                                                            font.pixelSize: 13
                                                            font.weight: Font.DemiBold
                                                            wrapMode: Text.WordWrap
                                                            textFormat: Text.PlainText
                                                        }
                                                        ActionButton {
                                                            objectName: "resetSingleGuardianProfileBtn_" + String(modelData.workload_mode || "") + "_" + String(modelData.metric_key || "")
                                                            compact: true
                                                            quiet: true
                                                            text: "Bu profili sıfırla"
                                                            onClicked: root.requestConfirm(
                                                                "reset_single_guardian",
                                                                String(modelData.workload_mode || ""),
                                                                "Tekil donanım profilini sıfırla",
                                                                "«" + String(modelData.workload_label_tr || modelData.workload_mode) + " · " + String(modelData.metric_label_tr || modelData.metric_key) + "» profili yedek alınarak sıfırlanacak ve yeni ölçümlerle yeniden öğrenilecek.",
                                                                false,
                                                                String(modelData.metric_key || "")
                                                            )
                                                        }
                                                    }
                                                    Text {
                                                        Layout.fillWidth: true
                                                        text: String(modelData.normal_summary_tr || "Öğrenme devam ediyor")
                                                        color: modelData.drift_flagged ? theme.warning : (modelData.ready ? theme.success : theme.textSecondary)
                                                        font.pixelSize: 12
                                                        font.weight: Font.DemiBold
                                                        wrapMode: Text.WordWrap
                                                        textFormat: Text.PlainText
                                                    }
                                                    Text {
                                                        Layout.fillWidth: true
                                                        text: String(modelData.progress_tr || ("Ölçüm sayısı: " + String(modelData.sample_count || 0) + " · Son güncelleme: " + String(modelData.updated_tr || "")))
                                                        color: theme.muted
                                                        font.pixelSize: 11
                                                        wrapMode: Text.WordWrap
                                                        textFormat: Text.PlainText
                                                    }
                                                    Text {
                                                        visible: root.profilesTechExpanded
                                                        Layout.fillWidth: true
                                                        text: String(modelData.technical_details_tr || "")
                                                        color: theme.muted
                                                        font.family: "monospace"
                                                        font.pixelSize: 11
                                                        wrapMode: Text.WordWrap
                                                        textFormat: Text.PlainText
                                                    }
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // --- GELİŞMİŞ 2: GELİŞTİRME ÖNERİLERİ, OTONOM ARAŞTIRMA VE GÜVENLİK SINIRLARI ---
                    UiScrollView {
                        id: proposalsScroll
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        contentWidth: availableWidth
                        ColumnLayout {
                            width: Math.max(0, proposalsScroll.availableWidth - 10)
                            spacing: 12

                            SurfaceCard {
                                Layout.fillWidth: true
                                implicitHeight: propNote.implicitHeight + 24
                                color: theme.surfaceAlt
                                border.color: theme.accentBorder
                                Text {
                                    id: propNote
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                                    text: "Güvenlik kuralı: İyileştirme önerileri önce yalıtılmış ortamda test edilir. Güvenlik kurallarına, izinlere veya sistem ayarlarına dokunan değişiklikler yapılmaz; onayladığınız her değişiklik tek tıkla geri alınabilir."
                                    color: theme.textSecondary
                                    font.pixelSize: 12
                                    wrapMode: Text.WordWrap
                                    textFormat: Text.PlainText
                                }
                            }

                            // Otonom Araştırma Durumu ve Ayarları
                            SurfaceCard {
                                objectName: "autonomousResearchCard"
                                Layout.fillWidth: true
                                implicitHeight: resCol.implicitHeight + 30
                                ColumnLayout {
                                    id: resCol
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 15 }
                                    spacing: 10

                                    Flow {
                                        Layout.fillWidth: true
                                        spacing: 10
                                        ColumnLayout {
                                            width: Math.min(parent.width, Math.max(220, parent.width - 170))
                                            spacing: 2
                                            Text { text: "Otonom Araştırma Durumu"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                            Text {
                                                objectName: "researchQuotaSubtitle"
                                                Layout.fillWidth: true
                                                text: String(root.researchState.quota_label_tr || ("Kota koruması: en az %" + String(root.cfg.min_quota_reserve_pct || 25) + " abonelik kotası her zaman sizin için saklanır."))
                                                color: theme.muted
                                                font.pixelSize: 12
                                                wrapMode: Text.WordWrap
                                                textFormat: Text.PlainText
                                            }
                                        }
                                        ActionButton {
                                            objectName: "runResearchNowBtn"
                                            compact: true
                                            primary: true
                                            glyph: "refresh"
                                            enabled: Boolean(root.cfg.enabled) && !(lrn && lrn.researchBusy)
                                            text: (lrn && lrn.researchBusy) ? "Araştırılıyor…" : "Şimdi Araştır"
                                            onClicked: if (lrn) lrn.runResearchNow()
                                        }
                                    }

                                    Text {
                                        Layout.fillWidth: true
                                        text: "Durum: " + String(root.researchState.current_state_tr || "Bekliyor")
                                            + " · Sıradaki zaman: " + String(root.researchState.next_run_tr || "Otomatik zamanlama kapalı")
                                        color: theme.textSecondary
                                        font.pixelSize: 12
                                        wrapMode: Text.WordWrap
                                        textFormat: Text.PlainText
                                    }

                                    Flow {
                                        Layout.fillWidth: true
                                        spacing: 10
                                        UiSwitch {
                                            objectName: "switchSelfImprovement"
                                            Layout.fillWidth: false
                                            enabled: Boolean(root.cfg.enabled)
                                            text: "Otonom geliştirme araştırması"
                                            checked: Boolean(root.cfg.self_improvement_research)
                                            onToggled: if (lrn) lrn.setSettingBool("self_improvement_research", checked)
                                        }
                                        UiCombo {
                                            label: "Araştırma sıklığı"
                                            objectName: "researchFrequencyCombo"
                                            implicitWidth: 140
                                            enabled: Boolean(root.cfg.enabled)
                                            model: root.freqLabels
                                            currentIndex: Math.max(0, root.freqKeys.indexOf(String(root.cfg.research_frequency || "weekly")))
                                            onActivated: if (lrn) lrn.setSettingStr("research_frequency", root.freqKeys[currentIndex])
                                        }
                                    }
                                }
                            }

                            Text {
                                text: "Bekleyen ve Doğrulanmış Geliştirme Önerileri (" + root.proposalsModel.length + ")"
                                color: theme.text
                                font.pixelSize: 14
                                font.weight: Font.DemiBold
                                textFormat: Text.PlainText
                            }

                            EmptyState {
                                visible: root.proposalsModel.length === 0
                                Layout.fillWidth: true
                                glyph: "wrench"
                                text: "Bekleyen veya doğrulanmış geliştirme önerisi yok."
                            }

                            Repeater {
                                id: proposalsRepeater
                                objectName: "proposalsRepeater"
                                model: root.proposalsModel
                                delegate: SurfaceCard {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    implicitHeight: prCol.implicitHeight + 30
                                    ColumnLayout {
                                        id: prCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 15 }
                                        spacing: 8
                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 10
                                            Text { Layout.fillWidth: true; text: String(modelData.title_tr || ""); color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                            Rectangle {
                                                implicitWidth: prSt.implicitWidth + 14
                                                implicitHeight: 22
                                                radius: 9
                                                readonly property color t: root.statusTone(modelData.status)
                                                color: Qt.rgba(t.r, t.g, t.b, 0.16)
                                                border.width: 1
                                                border.color: Qt.rgba(t.r, t.g, t.b, 0.45)
                                                Text { id: prSt; anchors.centerIn: parent; text: String(modelData.status_tr || root.statusLabel(modelData.status)); color: parent.t; font.pixelSize: 11; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                            }
                                        }
                                        Text { Layout.fillWidth: true; text: "Ne bulundu: " + String(modelData.finding_tr || modelData.summary_tr || ""); color: theme.text; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                        Text { Layout.fillWidth: true; text: "Beklenen fayda: " + String(modelData.benefit_tr || ""); color: theme.accentSoft; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                        Text { Layout.fillWidth: true; text: "Risk ve güvenlik: " + String(modelData.risk_tr || ""); color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                        Flow {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            ActionButton {
                                                compact: true
                                                quiet: true
                                                text: root.expandedProposalId === modelData.id ? "Teknik ayrıntıyı gizle" : "Teknik ayrıntılar ve kod farkı"
                                                onClicked: root.expandedProposalId = (root.expandedProposalId === modelData.id ? "" : String(modelData.id || ""))
                                            }
                                            ActionButton {
                                                objectName: "applyProposalBtn_" + String(modelData.id || "")
                                                visible: modelData.status === "verified_awaiting_owner"
                                                compact: true
                                                accentFill: true
                                                consent: true
                                                text: "Onayla ve Uygula"
                                                onClicked: root.requestConfirm(
                                                    "apply_proposal",
                                                    String(modelData.id || ""),
                                                    "Doğrulanmış iyileştirme önerisini uygula",
                                                    "Bu öneri yalıtılmış ortam testlerinden geçti. Uygulamadan önce tek tıkla geri alma yedeği saklanacak.",
                                                    false
                                                )
                                            }
                                            ActionButton {
                                                visible: modelData.status === "verified_awaiting_owner"
                                                compact: true
                                                quiet: true
                                                text: "Reddet"
                                                onClicked: if (lrn) lrn.actOnProposal(modelData.id, "reject")
                                            }
                                            ActionButton {
                                                visible: modelData.status === "applied"
                                                compact: true
                                                tone: "danger"
                                                text: "Önceki Sürüme Geri Dön"
                                                onClicked: root.requestConfirm("rollback_proposal", String(modelData.id || ""), "Öneriyi geri al", "Uygulanan değişiklik saklanan yedekle önceki sürüme döndürülecek.", true)
                                            }
                                        }
                                        Rectangle {
                                            visible: root.expandedProposalId === modelData.id
                                            Layout.fillWidth: true
                                            implicitHeight: prTechCol.implicitHeight + 18
                                            clip: true
                                            radius: 8
                                            color: theme.codeBg
                                            border.width: 1
                                            border.color: theme.borderSubtle
                                            ColumnLayout {
                                                id: prTechCol
                                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                                                spacing: 6
                                                Text { Layout.fillWidth: true; text: String(modelData.technical_details_tr || ""); color: theme.accentSoft; font.family: "monospace"; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                                Text { Layout.fillWidth: true; text: String(modelData.diff_text || "(kod farkı yok)"); color: theme.textSecondary; font.family: "monospace"; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                            }
                                        }
                                    }
                                }
                            }

                            // Gerçek Araştırma Geçmişi
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                Text {
                                    Layout.fillWidth: true
                                    text: "Gerçek Araştırma Geçmişi (" + root.researchRunsModel.length + ")"
                                    color: theme.text
                                    font.pixelSize: 14
                                    font.weight: Font.DemiBold
                                    textFormat: Text.PlainText
                                }
                                ActionButton {
                                    objectName: "clearResearchRunsBtn"
                                    visible: root.researchRunsModel.length > 0
                                    compact: true
                                    quiet: true
                                    glyph: "trash"
                                    text: "Geçmişi Temizle"
                                    onClicked: root.requestConfirm("clear_research_history", "research", "Araştırma geçmişini temizle", "Gerçek araştırma geçmişi kayıtları silinecek; öğrenilen dersler korunur.", true)
                                }
                            }

                            Repeater {
                                objectName: "researchRunsRepeater"
                                model: root.researchRunsModel
                                delegate: SurfaceCard {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    implicitHeight: rRunCol.implicitHeight + 24
                                    ColumnLayout {
                                        id: rRunCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                                        spacing: 5
                                        Text { Layout.fillWidth: true; text: String(modelData.topic_title_tr || ""); color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                        Text { Layout.fillWidth: true; text: String(modelData.result_plain_tr || modelData.summary_tr || ""); color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                        Flow {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            Text { text: String(modelData.created_tr || ""); color: theme.muted; font.pixelSize: 11; textFormat: Text.PlainText }
                                            ActionButton {
                                                objectName: "deleteResearchRunBtn_" + String(modelData.id || "")
                                                compact: true
                                                tone: "danger"
                                                text: "Sil"
                                                onClicked: root.requestConfirm("delete_research_run", String(modelData.id || ""), "Araştırma kaydını sil", "Bu araştırma kaydı geçmişten silinecek.", true)
                                            }
                                        }
                                    }
                                }
                            }

                            // Değişmez güvenlik sınırları (açılır çekmece)
                            SurfaceCard {
                                Layout.fillWidth: true
                                implicitHeight: techOverviewCol.implicitHeight + 26
                                color: theme.surfaceAlt
                                ColumnLayout {
                                    id: techOverviewCol
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 13 }
                                    spacing: 10
                                    RowLayout {
                                        Layout.fillWidth: true
                                        Text { Layout.fillWidth: true; text: "Teknik ayrıntılar ve değişmez güvenlik sınırları"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                        ActionButton {
                                            objectName: "overviewTechToggleBtn"
                                            compact: true
                                            quiet: true
                                            text: root.overviewTechExpanded ? "Gizle" : "Göster"
                                            onClicked: root.overviewTechExpanded = !root.overviewTechExpanded
                                        }
                                    }
                                    GridLayout {
                                        objectName: "overviewTechDrawer"
                                        visible: root.overviewTechExpanded
                                        Layout.fillWidth: true
                                        columns: root.width >= 760 ? 2 : 1
                                        columnSpacing: 12
                                        rowSpacing: 12
                                        KeyValueCard {
                                            title: "Değişmez Güvenlik Sınırları"
                                            glyph: "shield"
                                            iconColor: theme.success
                                            rows: [
                                                { label: "Güvenlik Anayasası", value: "Salt okunur · Değiştirilemez", highlight: true },
                                                { label: "Yetki / Onay Kapısı", value: "PermissionGate + fiziksel tıklama onayı" },
                                                { label: "Zehirlenme Koruması", value: "TR/EN tarama + Karantina + Dirilme Engeli" },
                                                { label: "Beceri Bütünlüğü", value: "0600 SKILL.md · SHA-256 + profil HMAC" }
                                            ]
                                        }
                                        KeyValueCard {
                                            title: "Depolama, Arama ve Kota Sınırları"
                                            glyph: "chip"
                                            iconColor: theme.accent
                                            rows: [
                                                { label: "Ortak Bellek", value: "Codex ↔ Gemini ACP (ve gelecek sağlayıcılar)", highlight: true },
                                                { label: "Ücretli API", value: "Yasak (0 USD)" },
                                                { label: "Yerel Arama Motoru", value: "SQLite 0600 WAL · Çift FTS5 + Türkçe eşanlamlı" },
                                                { label: "Gözlem Durumu", value: String(root.obsSummary.status_tr || "Hazır · Yeterli örneklem birikince özetlenir") }
                                            ]
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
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
                font.pixelSize: 11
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

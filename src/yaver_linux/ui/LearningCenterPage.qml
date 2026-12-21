import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Faz 6 Öğrenme Merkezi — Obsidian Black (#080808 / #191919 / #22D3EE) tasarım standardı.
// 6 gerçek veri sekmesi: Genel Bakış, Deneyimler, Dersler, Beceriler, Profiller, Geliştirme Önerileri.
// Doğal, sade Türkçe dil standardı; ham teknik veriler yalnızca Teknik Ayrıntılar çekmecesinde tutulur.
Item {
    id: root
    objectName: "learningCenterPage"
    Theme { id: theme }

    property int activeTab: 0
    property bool settingsOpen: false
    property bool researchOpen: false
    readonly property var recentLessons: lrn ? (lrn.recentLessons || []) : []
    property int skillSubTab: 0
    property bool overviewTechExpanded: false
    property bool profilesTechExpanded: false
    property bool guardEventsExpanded: false
    property string expandedEpisodeId: ""
    property string expandedLessonId: ""
    property string expandedSkillSlug: ""
    property string expandedProposalId: ""
    property string expandedResearchId: ""
    property string expandedGuardId: ""
    property string pendingActionKind: ""
    property string pendingActionTarget: ""
    property string pendingActionTitle: ""
    property string pendingActionBody: ""
    property string editingLessonId: ""
    property string editingLessonTitle: ""
    property string editingLessonBody: ""

    readonly property var lrn: (typeof learning !== "undefined" && learning) ? learning : null
    readonly property var cfg: lrn ? (lrn.settings || ({})) : ({})
    readonly property var cnt: lrn ? (lrn.counts || ({})) : ({})
    readonly property var impact: lrn ? (lrn.impactMetrics || ({})) : ({})
    readonly property var measurable: lrn ? (lrn.measurableStats || ({})) : ({})
    readonly property var staleLessonsModel: lrn ? (lrn.staleLessons || []) : []
    readonly property var comparisonRowsModel: lrn ? (lrn.comparisonRows || []) : []
    readonly property var episodesModel: lrn ? (lrn.episodes || []) : []
    readonly property var lessonsModel: lrn ? (lrn.lessons || []) : []
    readonly property var skillsModel: lrn ? (lrn.learnedSkillsList || lrn.skillsList || []) : []
    readonly property var bundledSkillsModel: lrn ? (lrn.bundledSkillsList || []) : []
    readonly property var skillCategoriesModel: lrn ? (lrn.skillCategories || []) : []
    readonly property var envSummary: lrn ? (lrn.environmentSummary || ({})) : ({})
    readonly property var desktopProfilesModel: lrn ? (lrn.desktopProfiles || []) : []
    readonly property var guardianProfilesModel: lrn ? (lrn.guardianProfiles || []) : []
    readonly property var proposalsModel: lrn ? (lrn.proposalsList || []) : []
    readonly property var researchRunsModel: lrn ? (lrn.researchRuns || []) : []
    readonly property var researchGuardModel: lrn ? (lrn.researchGuardEvents || []) : []
    readonly property var researchState: lrn ? (lrn.researchStatus || ({})) : ({})
    readonly property var researchProg: lrn ? (lrn.researchProgress || ({})) : ({})
    readonly property var obsSummary: lrn ? (lrn.observationSummary || ({})) : ({})

    readonly property bool speedMeasured: Boolean(impact && impact.speed_gain && impact.speed_gain.measured)
    readonly property bool errorMeasured: Boolean(impact && impact.error_prevention && impact.error_prevention.measured)
    readonly property bool quotaMeasured: Boolean(impact && impact.quota_saving && impact.quota_saving.measured)
    readonly property bool anyImpactMeasured: Boolean(impact && impact.any_measured && (speedMeasured || errorMeasured || quotaMeasured))

    readonly property var freqKeys: ["manual", "daily", "every_3_days", "weekly"]
    readonly property var freqLabels: ["Yalnız elle", "Günlük", "3 günde bir", "Haftalık"]

    function countLabel(label, n) {
        return Number(n || 0) > 0 ? (label + " (" + n + ")") : label
    }

    function requestConfirm(kind, target, title, body, destructive) {
        root.pendingActionKind = kind
        root.pendingActionTarget = target
        root.pendingActionTitle = title
        root.pendingActionBody = body
        confirmDialog.destructive = Boolean(destructive)
        confirmDialog.confirmText = destructive ? "Onayla ve Sil" : "Onayla"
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
        if (root.pendingActionKind === "delete_lesson") lrn.deleteLesson(root.pendingActionTarget)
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
    }

    function toneColor(name) {
        if (name === "success") return theme.success
        if (name === "warning") return theme.warning
        if (name === "danger") return theme.danger
        if (name === "accent") return theme.accent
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
        if (st === "disabled") return "Kapalı"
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
        if (visible && lrn) lrn.refresh()
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 14

        // Üst sekmeler ve yenileme düğmesi
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Flow {
                Layout.fillWidth: true
                spacing: 8
                TabAction { objectName: "tabLearningOverview"; text: "Genel Bakış"; selected: root.activeTab === 0; onClicked: root.activeTab = 0 }
                TabAction { objectName: "tabLearningExperiences"; text: root.countLabel("Deneyimler", root.cnt.episodes); selected: root.activeTab === 1; onClicked: root.activeTab = 1 }
                TabAction { objectName: "tabLearningLessons"; text: root.countLabel("Dersler", (root.cnt.lessons_active || 0) + (root.cnt.lessons_candidate || 0)); selected: root.activeTab === 2; onClicked: root.activeTab = 2 }
                TabAction { objectName: "tabLearningSkills"; text: root.countLabel("Beceriler", (root.cnt.skills_bundled_active || 0) + (root.cnt.skills_active || 0) + (root.cnt.skills_candidate || 0)); selected: root.activeTab === 3; onClicked: root.activeTab = 3 }
                TabAction { objectName: "tabLearningProfiles"; text: root.countLabel("Profiller", root.cnt.profiles_total); selected: root.activeTab === 4; onClicked: root.activeTab = 4 }
                TabAction { objectName: "tabLearningProposals"; text: root.countLabel("Geliştirme Önerileri", root.cnt.proposals_awaiting); selected: root.activeTab === 5; onClicked: root.activeTab = 5 }
            }
            ActionButton {
                objectName: "refreshLearningBtn"
                compact: true; quiet: true; glyph: "refresh"; text: "Yenile"
                onClicked: if (lrn) lrn.refreshFromUser()
            }
        }

        StatusBadge {
            objectName: "learningStatusBadge"
            visible: lrn && lrn.statusMessage && lrn.statusMessage.length > 0
            text: lrn ? lrn.statusMessage : ""
            tone: lrn ? lrn.statusTone : "success"
        }

        StackLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            currentIndex: root.activeTab

            // =================================================================
            // SEKME 0: GENEL BAKIŞ, KONTROLLER, OTONOM ARAŞTIRMA VE GERÇEK KATKI
            // =================================================================
            UiScrollView {
                id: overviewScroll
                objectName: "overviewScrollView"
                Layout.fillWidth: true; Layout.fillHeight: true
                contentWidth: availableWidth
                ColumnLayout {
                    width: overviewScroll.availableWidth - 10
                    spacing: 14

                    // Ana durum ve kontroller kartı
                    SurfaceCard {
                        objectName: "learningHeroCard"
                        Layout.fillWidth: true
                        implicitHeight: heroCol.implicitHeight + 36
                        ColumnLayout {
                            id: heroCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 18 }
                            spacing: 14

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 14
                                Rectangle {
                                    width: 48; height: 48; radius: 14
                                    readonly property color heroInk: root.cfg.enabled ? (root.cfg.observe_only ? theme.warning : theme.accent) : theme.muted
                                    color: Qt.rgba(heroInk.r, heroInk.g, heroInk.b, 0.14)
                                    border.width: 1
                                    border.color: Qt.rgba(heroInk.r, heroInk.g, heroInk.b, 0.36)
                                    LineIcon { anchors.centerIn: parent; width: 24; height: 24; kind: "bulb"; ink: parent.heroInk }
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 3
                                    Text {
                                        objectName: "learningHeroTitle"
                                        Layout.fillWidth: true
                                        text: !root.cfg.enabled
                                            ? "Öğrenme kapalı"
                                            : root.cfg.observe_only
                                                ? "Yalnızca gözlemleme modu açık"
                                                : "Öğrenme etkin"
                                        color: theme.text; font.pixelSize: 18; font.weight: Font.DemiBold
                                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        text: "Dersler bu bilgisayarda saklanır. Öğrenme, işlem izinlerinizi değiştirmez."
                                        color: theme.textSecondary; font.pixelSize: 12
                                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                }
                                ActionButton {
                                    objectName: "learningSettingsToggle"
                                    compact: true
                                    text: root.settingsOpen ? "Ayarları gizle" : "Öğrenme ayarları"
                                    onClicked: root.settingsOpen = !root.settingsOpen
                                }
                            }

                            Rectangle { visible: root.settingsOpen; Layout.fillWidth: true; height: 1; color: theme.border }

                            GridLayout {
                                visible: root.settingsOpen
                                Layout.fillWidth: true
                                columns: root.width >= 820 ? 2 : 1
                                columnSpacing: 24; rowSpacing: 12

                                RowLayout {
                                    Layout.fillWidth: true
                                    ColumnLayout {
                                        Layout.fillWidth: true; spacing: 2
                                        Text { text: "Öğrenmeyi etkinleştir"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                        Text { text: "Doğrulanan görev sonuçlarından ve sizin düzeltmelerinizden ders çıkarır."; color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; Layout.fillWidth: true; textFormat: Text.PlainText }
                                    }
                                    PillSwitch {
                                        objectName: "switchLearningEnabled"
                                        checked: Boolean(root.cfg.enabled)
                                        onToggled: if (lrn) lrn.setSettingBool("enabled", checked)
                                    }
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    ColumnLayout {
                                        Layout.fillWidth: true; spacing: 2
                                        Text { text: "Yalnızca gözlemle (ipucu verme)"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                        Text { text: "Deneyimleri kaydeder ancak yeni sohbetlerde yol gösterici ipucu olarak kullanmaz."; color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; Layout.fillWidth: true; textFormat: Text.PlainText }
                                    }
                                    PillSwitch {
                                        objectName: "switchObserveOnly"
                                        enabled: Boolean(root.cfg.enabled)
                                        checked: Boolean(root.cfg.observe_only)
                                        onToggled: if (lrn) lrn.setSettingBool("observe_only", checked)
                                    }
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    ColumnLayout {
                                        Layout.fillWidth: true; spacing: 2
                                        Text { text: "Codex ve Gemini ortak hafızası"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                        Text { text: "Bir yapay zekânın öğrendiği doğrulanmış yöntemi diğerinde de paylaşır."; color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; Layout.fillWidth: true; textFormat: Text.PlainText }
                                    }
                                    PillSwitch {
                                        objectName: "switchCrossProvider"
                                        enabled: Boolean(root.cfg.enabled)
                                        checked: Boolean(root.cfg.cross_provider_sync)
                                        onToggled: if (lrn) lrn.setSettingBool("cross_provider_sync", checked)
                                    }
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    ColumnLayout {
                                        Layout.fillWidth: true; spacing: 2
                                        Text { text: "Uygulama hız profilleri"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                        Text { text: "Her uygulama için en hızlı ve en az ekran görüntüsü gerektiren yöntemi öğrenir."; color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; Layout.fillWidth: true; textFormat: Text.PlainText }
                                    }
                                    PillSwitch {
                                        objectName: "switchDesktopProfiling"
                                        enabled: Boolean(root.cfg.enabled)
                                        checked: Boolean(root.cfg.desktop_profiling)
                                        onToggled: if (lrn) lrn.setSettingBool("desktop_profiling", checked)
                                    }
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    ColumnLayout {
                                        Layout.fillWidth: true; spacing: 2
                                        Text { text: "Sistemin normal davranışını öğren"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                        Text { text: "Boşta, oyun ve yoğun yükteki sıcaklık ile bellek aralıklarını öğrenerek gereksiz uyarıları azaltır; kritik güvenlik sınırlarını değiştirmez."; color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; Layout.fillWidth: true; textFormat: Text.PlainText }
                                    }
                                    PillSwitch {
                                        objectName: "switchMuhafızLearning"
                                        enabled: Boolean(root.cfg.enabled)
                                        checked: Boolean(root.cfg.guardian_baseline_learning)
                                        onToggled: if (lrn) lrn.setSettingBool("guardian_baseline_learning", checked)
                                    }
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    ColumnLayout {
                                        Layout.fillWidth: true; spacing: 2
                                        Text { text: "Otonom geliştirme araştırması"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                        Text { text: "Varsayılan kapalıdır. Bilgisayar boştayken resmî kaynakları izleyebilir; ücretli hizmet kullanmaz ve siz onaylamadan değişiklik yapmaz."; color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; Layout.fillWidth: true; textFormat: Text.PlainText }
                                    }
                                    PillSwitch {
                                        objectName: "switchSelfImprovement"
                                        enabled: Boolean(root.cfg.enabled)
                                        checked: Boolean(root.cfg.self_improvement_research)
                                        onToggled: if (lrn) lrn.setSettingBool("self_improvement_research", checked)
                                    }
                                }
                            }
                        }
                    }

                    SurfaceCard {
                        Layout.fillWidth: true
                        implicitHeight: recentColumn.implicitHeight + 36
                        ColumnLayout {
                            id: recentColumn
                            anchors { top: parent.top; left: parent.left; right: parent.right; margins: 18 }
                            spacing: 12
                            Text {
                                text: "Son öğrenilenler"
                                color: theme.text; font.pixelSize: 17; font.weight: Font.DemiBold
                            }
                            Text {
                                Layout.fillWidth: true
                                visible: !root.recentLessons.length
                                text: "Henüz etkin bir ders yok. Doğrulanan yöntemleri ve hangi işlerde kullanılacağını burada görebilirsiniz."
                                color: theme.textSecondary; wrapMode: Text.Wrap; font.pixelSize: 14
                            }
                            Repeater {
                                model: root.recentLessons
                                delegate: ColumnLayout {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    spacing: 5
                                    Text {
                                        Layout.fillWidth: true
                                        text: modelData.what_learned_tr || modelData.display_title_tr || ""
                                        color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold
                                        wrapMode: Text.Wrap; textFormat: Text.PlainText
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        text: modelData.how_used_tr || ""
                                        color: theme.textSecondary; font.pixelSize: 13
                                        wrapMode: Text.Wrap; textFormat: Text.PlainText
                                    }
                                }
                            }
                        }
                    }

                    SurfaceCard {
                        objectName: "learningMaintenanceCard"
                        Layout.fillWidth: true
                        implicitHeight: maintCol.implicitHeight + 32
                        property var ms: lrn ? (lrn.maintenanceSummary || {}) : {}
                        property var cap: ms.capacity || {}
                        property var lastRun: ms.lastRun || {}
                        ColumnLayout {
                            id: maintCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
                            spacing: 10

                            RowLayout {
                                Layout.fillWidth: true
                                Text {
                                    Layout.fillWidth: true
                                    text: "Otomatik öğrenme bakımı ve kapasite"
                                    color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold
                                    textFormat: Text.PlainText
                                }
                                ActionButton {
                                    objectName: "btnRunLearningMaintenance"
                                    text: "Bakımı şimdi çalıştır"
                                    compact: true
                                    onClicked: if (lrn) lrn.runMaintenanceNow("auto")
                                }
                            }

                            Text {
                                Layout.fillWidth: true
                                text: parent.parent.lastRun.summaryTr || "Bilgisayar boşta olduğunda günlük, haftalık ve aylık otomatik bakım çalışır."
                                color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }

                            Text {
                                Layout.fillWidth: true
                                text: "Kapasite hedefleri: Etkin ders " + (parent.parent.cap.active_lessons || 0) + "/" + (parent.parent.cap.active_lessons_target || 200)
                                    + " · Öğrenilen beceri " + (parent.parent.cap.active_skills || 0) + "/" + (parent.parent.cap.active_skills_target || 100)
                                    + " · Bekleyen " + (parent.parent.cap.pending_lessons || 0) + "/" + (parent.parent.cap.pending_lessons_target || 50)
                                    + " · Ham deneyim " + (parent.parent.cap.raw_episodes || 0) + "/" + (parent.parent.cap.raw_episodes_target || 500)
                                    + " · Arşiv " + (parent.parent.cap.archived_lessons || 0) + "/" + (parent.parent.cap.archived_lessons_target || 1000)
                                    + " · Uygulama profili " + (parent.parent.cap.app_profiles || 0) + "/" + (parent.parent.cap.app_profiles_target || 200)
                                    + " (" + (parent.parent.cap.bundled_skills_protected || 67) + " hazır Linux becerisi ve kişisel hafıza ayrı korunur)"
                                color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }
                        }
                    }

                    // Ölçülen gerçek performans kazanımları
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
                                Text {
                                    Layout.fillWidth: true
                                    text: "Öğrenmenin etkisi"
                                    color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold
                                    textFormat: Text.PlainText
                                }
                                Text {
                                    visible: root.anyImpactMeasured
                                    text: "Yalnızca doğrulanmış ölçümler"
                                    color: theme.muted; font.pixelSize: 11; textFormat: Text.PlainText
                                }
                            }

                            Text {
                                objectName: "impactUnmeasuredNote"
                                visible: !root.anyImpactMeasured
                                Layout.fillWidth: true
                                text: "Ölçüm sürüyor. Benzer görevlerde yeterli veri toplandığında hız, hata ve kota farkını burada göreceksiniz."
                                color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }

                            GridLayout {
                                visible: root.anyImpactMeasured
                                Layout.fillWidth: true
                                columns: root.width >= 760 ? 3 : 1
                                columnSpacing: 12; rowSpacing: 12

                                Rectangle {
                                    objectName: "impactSpeedCard"
                                    visible: root.speedMeasured
                                    Layout.fillWidth: true
                                    implicitHeight: spCol.implicitHeight + 24
                                    radius: 12; color: theme.surfaceAlt
                                    border.width: 1; border.color: theme.accentBorder
                                    ColumnLayout {
                                        id: spCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                                        spacing: 4
                                        Text { text: "Hız Kazancı"; color: theme.muted; font.pixelSize: 12; font.weight: Font.Medium; textFormat: Text.PlainText }
                                        Text { text: root.speedMeasured ? String(root.impact.speed_gain.display_value || "") : ""; color: theme.accent; font.pixelSize: 18; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                        Text { Layout.fillWidth: true; text: root.speedMeasured ? String(root.impact.speed_gain.display_detail || "") : ""; color: theme.textSecondary; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                    }
                                }

                                Rectangle {
                                    objectName: "impactErrorCard"
                                    visible: root.errorMeasured
                                    Layout.fillWidth: true
                                    implicitHeight: errCol.implicitHeight + 24
                                    radius: 12; color: theme.surfaceAlt
                                    border.width: 1; border.color: Qt.rgba(theme.success.r, theme.success.g, theme.success.b, 0.4)
                                    ColumnLayout {
                                        id: errCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                                        spacing: 4
                                        Text { text: "Dersle İlk Denemede Başarı"; color: theme.muted; font.pixelSize: 12; font.weight: Font.Medium; textFormat: Text.PlainText }
                                        Text { text: root.errorMeasured ? String(root.impact.error_prevention.display_value || "") : ""; color: theme.success; font.pixelSize: 18; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                        Text { Layout.fillWidth: true; text: root.errorMeasured ? String(root.impact.error_prevention.display_detail || "") : ""; color: theme.textSecondary; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                    }
                                }

                                Rectangle {
                                    objectName: "impactQuotaCard"
                                    visible: root.quotaMeasured
                                    Layout.fillWidth: true
                                    implicitHeight: qCol.implicitHeight + 24
                                    radius: 12; color: theme.surfaceAlt
                                    border.width: 1; border.color: theme.border
                                    ColumnLayout {
                                        id: qCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                                        spacing: 4
                                        Text { text: "Kota ve Ekran Görüntüsü Tasarrufu"; color: theme.muted; font.pixelSize: 12; font.weight: Font.Medium; textFormat: Text.PlainText }
                                        Text { text: root.quotaMeasured ? String(root.impact.quota_saving.display_value || "") : ""; color: theme.text; font.pixelSize: 18; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                        Text { Layout.fillWidth: true; text: root.quotaMeasured ? String(root.impact.quota_saving.display_detail || "") : ""; color: theme.textSecondary; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                    }
                                }
                            }
                        }
                    }

                    // Ölçülebilir İstatistikler, Öncesi/Sonrası (A/B) Karşılaştırma ve Eskiyen Ders Özeti
                    SurfaceCard {
                        objectName: "measurableStatsCard"
                        Layout.fillWidth: true
                        implicitHeight: mStatsCol.implicitHeight + 32
                        ColumnLayout {
                            id: mStatsCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
                            spacing: 12

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10
                                ColumnLayout {
                                    Layout.fillWidth: true; spacing: 2
                                    Text {
                                        text: "İstatistikler ve Gelişim Özeti"
                                        color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold
                                        textFormat: Text.PlainText
                                    }
                                    Text {
                                        objectName: "measurableStatusText"
                                        Layout.fillWidth: true
                                        text: String(root.measurable.status_message_tr || "Yeterli karşılaştırma verisi henüz oluşmadı")
                                        color: Boolean(root.measurable.sufficient_data) ? theme.success : theme.muted
                                        font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                }
                                Rectangle {
                                    implicitWidth: mBadgeTxt.implicitWidth + 14; implicitHeight: 22; radius: 9
                                    readonly property color tc: Boolean(root.measurable.sufficient_data) ? theme.success : theme.muted
                                    color: Qt.rgba(tc.r, tc.g, tc.b, 0.14)
                                    border.width: 1; border.color: Qt.rgba(tc.r, tc.g, tc.b, 0.42)
                                    Text {
                                        id: mBadgeTxt
                                        anchors.centerIn: parent
                                        text: Boolean(root.measurable.sufficient_data) ? "Eşdeğer A/B Ölçümü" : "Veri Toplanıyor"
                                        color: parent.tc; font.pixelSize: 11; font.weight: Font.DemiBold
                                        textFormat: Text.PlainText
                                    }
                                }
                            }

                            GridLayout {
                                Layout.fillWidth: true
                                columns: root.width >= 760 ? 4 : 2
                                columnSpacing: 10; rowSpacing: 10

                                Rectangle {
                                    objectName: "statSuccessRateBox"
                                    Layout.fillWidth: true; implicitHeight: srCol.implicitHeight + 20
                                    radius: 10; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                                    ColumnLayout {
                                        id: srCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 3
                                        Text { text: "Genel Başarı Oranı"; color: theme.muted; font.pixelSize: 11; textFormat: Text.PlainText }
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(root.measurable.overall_success_rate_tr || "Henüz ölçüm yok")
                                            color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Toplam " + String(root.measurable.total_episodes || 0) + " görev · Ort. süre: " + String(root.measurable.avg_episode_duration_tr || "—")
                                            color: theme.muted; font.pixelSize: 10; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                    }
                                }

                                Rectangle {
                                    objectName: "statDurationSavingBox"
                                    Layout.fillWidth: true; implicitHeight: dsCol.implicitHeight + 20
                                    radius: 10; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                                    ColumnLayout {
                                        id: dsCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 3
                                        Text { text: "Süre Farkı (Önce/Sonra)"; color: theme.muted; font.pixelSize: 11; textFormat: Text.PlainText }
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(root.measurable.duration_saving_tr || "Henüz yeterli eşdeğer ölçüm yok")
                                            color: Boolean(root.measurable.sufficient_data) ? theme.accent : theme.textSecondary
                                            font.pixelSize: 13; font.weight: Font.DemiBold
                                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Aynı görev türü ve aynı model"
                                            color: theme.muted; font.pixelSize: 10; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                    }
                                }

                                Rectangle {
                                    objectName: "statTokenSavingBox"
                                    Layout.fillWidth: true; implicitHeight: tsCol.implicitHeight + 20
                                    radius: 10; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                                    ColumnLayout {
                                        id: tsCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 3
                                        Text { text: "Token Farkı (Önce/Sonra)"; color: theme.muted; font.pixelSize: 11; textFormat: Text.PlainText }
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(root.measurable.token_saving_tr || "Henüz yeterli eşdeğer ölçüm yok")
                                            color: Boolean(root.measurable.sufficient_data) ? theme.success : theme.textSecondary
                                            font.pixelSize: 13; font.weight: Font.DemiBold
                                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(root.measurable.total_tokens_tr || "Token ölçümü yok")
                                            color: theme.muted; font.pixelSize: 10; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                    }
                                }

                                Rectangle {
                                    objectName: "statStaleLessonsBox"
                                    Layout.fillWidth: true; implicitHeight: slCol.implicitHeight + 20
                                    radius: 10; color: theme.surfaceAlt
                                    border.width: 1; border.color: Number(root.measurable.stale_count || 0) > 0 ? theme.warning : theme.borderSubtle
                                    ColumnLayout {
                                        id: slCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 3
                                        Text { text: "Kullanılmayan / Eskiyen"; color: theme.muted; font.pixelSize: 11; textFormat: Text.PlainText }
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(root.measurable.stale_count || 0) + " ders"
                                            color: Number(root.measurable.stale_count || 0) > 0 ? theme.warning : theme.text
                                            font.pixelSize: 13; font.weight: Font.DemiBold
                                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Araç farkı: " + String(root.measurable.tool_saving_tr || "Henüz yeterli eşdeğer ölçüm yok")
                                            color: theme.muted; font.pixelSize: 10; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                    }
                                }
                            }

                            // Eşdeğer görev öncesi / sonrası karşılaştırma tablosu
                            ColumnLayout {
                                objectName: "abComparisonSection"
                                Layout.fillWidth: true
                                spacing: 6
                                visible: root.comparisonRowsModel.length > 0

                                Text {
                                    text: "Öğrenme Öncesi / Sonrası Karşılaştırma Tablosu"
                                    color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                                    textFormat: Text.PlainText
                                }

                                Repeater {
                                    model: root.comparisonRowsModel
                                    delegate: Rectangle {
                                        required property var modelData
                                        Layout.fillWidth: true
                                        implicitHeight: cmpRowCol.implicitHeight + 16
                                        radius: 9; color: theme.surfaceAlt
                                        border.width: 1; border.color: theme.borderSubtle
                                        ColumnLayout {
                                            id: cmpRowCol
                                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                            spacing: 4
                                            RowLayout {
                                                Layout.fillWidth: true; spacing: 8
                                                Text {
                                                    Layout.fillWidth: true
                                                    text: String(modelData.domain_label_tr || "") + " · " + String(modelData.model_id || "")
                                                    color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold
                                                    wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                                }
                                                Text {
                                                    text: String(modelData.samples_tr || "")
                                                    color: theme.muted; font.pixelSize: 11; textFormat: Text.PlainText
                                                }
                                            }
                                            Text {
                                                Layout.fillWidth: true
                                                text: "Süre: " + String(modelData.before_duration_tr || "—") + " → " + String(modelData.after_duration_tr || "—")
                                                    + " (" + String(modelData.duration_diff_tr || "—") + ")"
                                                    + " · Token: " + String(modelData.before_tokens_tr || "—") + " → " + String(modelData.after_tokens_tr || "—")
                                                    + " (" + String(modelData.token_diff_tr || "—") + ")"
                                                    + " · Araç: " + String(modelData.tools_tr || "—")
                                                    + " · Başarı: " + String(modelData.success_diff_tr || "—")
                                                color: theme.textSecondary; font.pixelSize: 11
                                                wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                            }
                                        }
                                    }
                                }
                            }

                            // Kullanılmayan / eskiyen dersler özet listesi ve onaylı temizlik düğmesi
                            Rectangle {
                                objectName: "staleLessonsPanel"
                                visible: root.staleLessonsModel.length > 0
                                Layout.fillWidth: true
                                implicitHeight: stalePanelCol.implicitHeight + 20
                                radius: 10; color: theme.surfaceAlt
                                border.width: 1; border.color: Qt.rgba(theme.warning.r, theme.warning.g, theme.warning.b, 0.45)
                                ColumnLayout {
                                    id: stalePanelCol
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                    spacing: 6
                                    RowLayout {
                                        Layout.fillWidth: true; spacing: 8
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Kullanılmayan veya Eskiyen Dersler (" + root.staleLessonsModel.length + ")"
                                            color: theme.warning; font.pixelSize: 12; font.weight: Font.DemiBold
                                            textFormat: Text.PlainText
                                        }
                                        ActionButton {
                                            objectName: "inspectStaleLessonsBtn"
                                            compact: true; quiet: true
                                            text: "Derslerde göster"
                                            onClicked: {
                                                if (lrn) lrn.setLessonFilter("stale")
                                                root.activeTab = 2
                                            }
                                        }
                                        ActionButton {
                                            objectName: "cleanupStaleLessonsBtn"
                                            visible: Number(root.measurable.cleanable_stale_count || 0) > 0
                                            compact: true; tone: "warning"
                                            text: "Eskiyenleri Arşivle"
                                            onClicked: root.requestConfirm(
                                                "cleanup_stale_lessons",
                                                "",
                                                "Eskiyen dersleri arşivle",
                                                "30 günden uzun süredir kullanılmayan veya düşük başarı oranlı sabitlenmemiş dersler yedek alındıktan sonra Arşiv'e taşınacak.",
                                                false
                                            )
                                        }
                                    }
                                    Repeater {
                                        model: root.staleLessonsModel.slice(0, 5)
                                        delegate: Text {
                                            required property var modelData
                                            Layout.fillWidth: true
                                            text: "• " + String(modelData.title_tr || "") + " — " + String(modelData.stale_reason_tr || "")
                                                + (modelData.pinned ? " (Sabitli · korunur)" : "")
                                            color: theme.textSecondary; font.pixelSize: 11
                                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // 4'lü özet sayaç şeridi
                    GridLayout {
                        Layout.fillWidth: true
                        columns: root.width >= 760 ? 4 : 2
                        columnSpacing: 12; rowSpacing: 12

                        MetricSummaryTile {
                            objectName: "kpiLessons"
                            label: "Etkin Ders"
                            value: String(root.cnt.lessons_active || 0)
                            glyph: "check"
                            toneColor: theme.success
                            onClicked: root.activeTab = 2
                        }
                        MetricSummaryTile {
                            objectName: "kpiSkills"
                            label: "Hazır beceri"
                            value: String(root.cnt.skills_bundled_active || 0)
                            glyph: "layers"
                            toneColor: theme.accent
                            onClicked: root.activeTab = 3
                        }
                        MetricSummaryTile {
                            objectName: "kpiLearnedSkills"
                            label: "Öğrenilen beceri"
                            value: String(root.cnt.skills_active || 0)
                            glyph: "gauge"
                            toneColor: theme.accentSoft
                            onClicked: root.activeTab = 3
                        }
                        MetricSummaryTile {
                            objectName: "kpiReview"
                            label: "İnceleme Bekleyen"
                            value: String(root.cnt.review_badge || 0)
                            glyph: "alert"
                            toneColor: (root.cnt.review_badge || 0) > 0 ? theme.warning : theme.muted
                            onClicked: {
                                if ((root.cnt.proposals_awaiting || 0) > 0) root.activeTab = 5
                                else if ((root.cnt.skills_candidate || 0) > 0) root.activeTab = 3
                                else { if (lrn) lrn.setLessonFilter("quarantined"); root.activeTab = 2 }
                            }
                        }
                    }

                    Flow {
                        Layout.fillWidth: true
                        spacing: 10
                        ActionButton {
                            objectName: "researchToggle"
                            text: root.researchOpen ? "Araştırma ayarlarını gizle" : "Araştırma ve zamanlama"
                            onClicked: root.researchOpen = !root.researchOpen
                        }
                        ActionButton {
                            text: "Veri yönetimi"
                            onClicked: root.activeTab = 2
                        }
                        ActionButton {
                            objectName: "heroInspectProposalsBtn"
                            text: "Önerileri incele"
                            onClicked: root.activeTab = 5
                        }
                    }
                    // Otonom Araştırma Durumu, Sonraki Zamanı ve Ayarları
                    SurfaceCard {
                        objectName: "autonomousResearchCard"
                        visible: root.researchOpen || Boolean(root.researchProg.running)
                        Layout.fillWidth: true
                        implicitHeight: resCol.implicitHeight + 32
                        ColumnLayout {
                            id: resCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
                            spacing: 12

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10
                                ColumnLayout {
                                    Layout.fillWidth: true; spacing: 2
                                    Text { text: "Otonom Araştırma Durumu ve Ayarları"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                    Text {
                                        objectName: "researchQuotaSubtitle"
                                        Layout.fillWidth: true
                                        text: String(root.researchState.quota_label_tr || ("Kota koruması: en az %" + String(root.cfg.min_quota_reserve_pct || 25) + " abonelik kotası her zaman sizin için saklanır."))
                                            + (root.researchState.last_refreshed_tr ? (" · Son kontrol: " + String(root.researchState.last_refreshed_tr)) : "")
                                        color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                }
                                ActionButton {
                                    objectName: "runResearchNowBtn"
                                    compact: true; primary: true; glyph: "refresh"
                                    enabled: Boolean(root.cfg.enabled) && !(lrn && lrn.researchBusy)
                                    text: (lrn && lrn.researchBusy) ? "Araştırılıyor…" : "Şimdi Araştır"
                                    onClicked: if (lrn) lrn.runResearchNow()
                                }
                            }

                            // 4 net araştırma yönetimi kutusu: Mevcut durum / Sıradaki zaman / Son başarılı / Son girişim & günlük kota
                            GridLayout {
                                Layout.fillWidth: true
                                columns: root.width >= 820 ? 2 : 1
                                columnSpacing: 10; rowSpacing: 10

                                Rectangle {
                                    objectName: "researchCurrentStateBox"
                                    Layout.fillWidth: true; Layout.fillHeight: true
                                    Layout.minimumHeight: 68
                                    implicitHeight: rsCurCol.implicitHeight + 20
                                    radius: 10; color: theme.surfaceAlt
                                    border.width: 1
                                    border.color: {
                                        var c = root.toneColor(root.researchState.current_state_tone)
                                        return Qt.rgba(c.r, c.g, c.b, 0.35)
                                    }
                                    ColumnLayout {
                                        id: rsCurCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 3
                                        Text { text: "Mevcut durum"; color: theme.muted; font.pixelSize: 11; font.weight: Font.Medium; textFormat: Text.PlainText }
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(root.researchState.current_state_tr || "Bekliyor")
                                            color: root.toneColor(root.researchState.current_state_tone)
                                            font.pixelSize: 12; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                    }
                                }

                                Rectangle {
                                    objectName: "researchNextRunBox"
                                    Layout.fillWidth: true; Layout.fillHeight: true
                                    Layout.minimumHeight: 68
                                    implicitHeight: rsNextCol.implicitHeight + 20
                                    radius: 10; color: theme.surfaceAlt
                                    border.width: 1; border.color: theme.borderSubtle
                                    ColumnLayout {
                                        id: rsNextCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 3
                                        Text { text: "Sıradaki araştırma zamanı"; color: theme.muted; font.pixelSize: 11; font.weight: Font.Medium; textFormat: Text.PlainText }
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(root.researchState.next_run_tr || "Otomatik zamanlama kapalı")
                                            color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                    }
                                }

                                Rectangle {
                                    objectName: "researchLastSuccessBox"
                                    Layout.fillWidth: true; Layout.fillHeight: true
                                    Layout.minimumHeight: 68
                                    implicitHeight: rsSuccCol.implicitHeight + 20
                                    radius: 10; color: theme.surfaceAlt
                                    border.width: 1; border.color: theme.borderSubtle
                                    ColumnLayout {
                                        id: rsSuccCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 3
                                        Text { text: "Son başarılı araştırma"; color: theme.muted; font.pixelSize: 11; font.weight: Font.Medium; textFormat: Text.PlainText }
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(root.researchState.last_success_tr || "Henüz yeni kazanımlı araştırma tamamlanmadı")
                                            color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                    }
                                }

                                Rectangle {
                                    objectName: "researchLastResultBox"
                                    Layout.fillWidth: true; Layout.fillHeight: true
                                    Layout.minimumHeight: 68
                                    implicitHeight: rsLastCol.implicitHeight + 20
                                    radius: 10; color: theme.surfaceAlt
                                    border.width: 1; border.color: theme.borderSubtle
                                    ColumnLayout {
                                        id: rsLastCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 3
                                        Text { text: "Son girişim · " + String(root.researchState.daily_quota_label_tr || "Günlük kota: %0,0"); color: theme.muted; font.pixelSize: 11; font.weight: Font.Medium; wrapMode: Text.WordWrap; Layout.fillWidth: true; textFormat: Text.PlainText }
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(root.researchState.last_attempt_tr || "Henüz girişim yapılmadı")
                                            color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                    }
                                }
                            }

                            // Canlı ilerleme, araştırılan konu, bulunan kaynaklar ve kota/engel bildirimi
                            Rectangle {
                                id: liveProgressPanel
                                objectName: "researchLiveProgressPanel"
                                readonly property bool isRunning: Boolean(root.researchProg.running) || Boolean(lrn && lrn.researchBusy)
                                readonly property string activeBlocker: String(root.researchProg.blocker_tr || root.researchState.blocker_tr || "")
                                readonly property string activeBlockerTone: String(root.researchProg.blocker_tone || root.researchState.blocker_tone || "warning")
                                readonly property var liveSources: root.researchProg.sources || []
                                readonly property bool hasContent: isRunning
                                    || Boolean(root.researchProg.stage_tr)
                                    || Boolean(root.researchProg.outcome_tr)
                                    || activeBlocker.length > 0
                                visible: hasContent
                                Layout.fillWidth: true
                                implicitHeight: liveProgCol.implicitHeight + 22
                                radius: 10
                                color: theme.surfaceAlt
                                border.width: 1
                                border.color: {
                                    var c = isRunning
                                        ? theme.accent
                                        : (activeBlocker.length > 0
                                            ? root.toneColor(activeBlockerTone === "info" ? "accent" : activeBlockerTone)
                                            : theme.success)
                                    return Qt.rgba(c.r, c.g, c.b, 0.36)
                                }

                                ColumnLayout {
                                    id: liveProgCol
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 11 }
                                    spacing: 8

                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        visible: liveProgressPanel.isRunning || Boolean(root.researchProg.stage_tr)

                                        UiBusy {
                                            visible: liveProgressPanel.isRunning
                                            running: liveProgressPanel.isRunning
                                            implicitWidth: 16; implicitHeight: 16
                                        }
                                        Text {
                                            objectName: "researchLiveStageText"
                                            Layout.fillWidth: true
                                            text: String(root.researchProg.stage_tr || (liveProgressPanel.isRunning ? "Araştırma çalışıyor…" : ""))
                                            color: liveProgressPanel.isRunning
                                                ? theme.accent
                                                : (Boolean(root.researchProg.outcome_tr)
                                                    ? theme.success
                                                    : (liveProgressPanel.activeBlocker.length > 0 ? theme.warning : theme.success))
                                            font.pixelSize: 12; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                        Rectangle {
                                            visible: Boolean(root.researchProg.auto_resumed)
                                            radius: 9; height: 20; implicitWidth: autoResLbl.implicitWidth + 14
                                            color: Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.14)
                                            border.width: 1; border.color: Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.38)
                                            Text {
                                                id: autoResLbl
                                                anchors.centerIn: parent
                                                text: "Otomatik devam etti"
                                                color: theme.accent; font.pixelSize: 10; font.weight: Font.DemiBold; textFormat: Text.PlainText
                                            }
                                        }
                                        Text {
                                            visible: liveProgressPanel.isRunning
                                            text: "%" + String(root.researchProg.percent || 0)
                                            color: theme.accent; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText
                                        }
                                    }

                                    UiProgress {
                                        objectName: "researchLiveProgressBar"
                                        visible: liveProgressPanel.isRunning
                                        Layout.fillWidth: true
                                        from: 0; to: 1
                                        value: Math.max(0.05, Math.min(1.0, Number(root.researchProg.percent || 0) / 100.0))
                                    }

                                    Text {
                                        objectName: "researchLiveTopicText"
                                        Layout.fillWidth: true
                                        visible: Boolean(root.researchProg.topic_title_tr)
                                        text: "Araştırılan konu: " + String(root.researchProg.topic_title_tr || "")
                                        color: theme.text; font.pixelSize: 12; font.weight: Font.Medium; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }

                                    ColumnLayout {
                                        objectName: "researchLiveSourcesCol"
                                        Layout.fillWidth: true
                                        spacing: 4
                                        visible: liveProgressPanel.liveSources.length > 0
                                        Text {
                                            text: "İncelenen / bulunan kaynaklar:"
                                            color: theme.muted; font.pixelSize: 11; font.weight: Font.Medium; textFormat: Text.PlainText
                                        }
                                        Repeater {
                                            model: liveProgressPanel.liveSources
                                            RowLayout {
                                                id: srcRow
                                                Layout.fillWidth: true
                                                spacing: 6
                                                readonly property string srcUrl: String(modelData.url || "")
                                                readonly property bool isWebUrl: srcUrl.indexOf("https://") === 0 || srcUrl.indexOf("http://") === 0
                                                Text {
                                                    Layout.fillWidth: true
                                                    text: "• " + (modelData.kind ? ("[" + String(modelData.kind) + "] ") : "")
                                                        + String(modelData.title || srcRow.srcUrl || "Resmî kaynak")
                                                        + (modelData.published ? (" (" + String(modelData.published) + ")") : "")
                                                        + (srcRow.isWebUrl ? " ↗" : "")
                                                    color: srcRow.isWebUrl ? theme.accent : theme.textSecondary
                                                    font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                                    MouseArea {
                                                        anchors.fill: parent
                                                        enabled: srcRow.isWebUrl
                                                        cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                                                        onClicked: Qt.openUrlExternally(srcRow.srcUrl)
                                                    }
                                                }
                                            }
                                        }
                                    }

                                    Text {
                                        objectName: "researchLiveOutcomeText"
                                        Layout.fillWidth: true
                                        visible: Boolean(root.researchProg.outcome_tr) && !liveProgressPanel.isRunning
                                        text: String(root.researchProg.outcome_tr || "")
                                        color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }

                                    Text {
                                        objectName: "researchBlockerText"
                                        Layout.fillWidth: true
                                        visible: liveProgressPanel.activeBlocker.length > 0
                                        text: liveProgressPanel.activeBlocker
                                        color: root.toneColor(liveProgressPanel.activeBlockerTone === "info" ? "accent" : liveProgressPanel.activeBlockerTone)
                                        font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                }
                            }

                            Text {
                                Layout.fillWidth: true
                                visible: Boolean(root.researchState.last_summary_tr) && !Boolean(root.researchProg.outcome_tr)
                                text: "Son bulgu özeti: " + String(root.researchState.last_summary_tr || "")
                                color: theme.accentSoft; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }
                            Text {
                                Layout.fillWidth: true
                                visible: Boolean(root.researchState.latest_guard_note_tr)
                                text: String(root.researchState.latest_guard_note_tr || "")
                                color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }

                            Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle }

                            Flow {
                                Layout.fillWidth: true
                                spacing: 12
                                Row {
                                    spacing: 6
                                    Text { text: "Sıklık"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter }
                                    UiCombo { label: "Araştırma sıklığı"
                                        objectName: "researchFrequencyCombo"
                                        implicitWidth: 130
                                        enabled: Boolean(root.cfg.enabled)
                                        model: root.freqLabels
                                        currentIndex: Math.max(0, root.freqKeys.indexOf(String(root.cfg.research_frequency || "weekly")))
                                        onActivated: if (lrn) lrn.setSettingStr("research_frequency", root.freqKeys[currentIndex])
                                    }
                                }
                                Row {
                                    spacing: 6
                                    Text { text: "En az kalan kota"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter }
                                    UiCombo { label: "En az kalan kota"
                                        objectName: "researchQuotaReserveCombo"
                                        implicitWidth: 96
                                        enabled: Boolean(root.cfg.enabled)
                                        model: ["%15", "%25", "%35", "%50"]
                                        readonly property var vals: [15, 25, 35, 50]
                                        currentIndex: {
                                            var cur = Number(root.cfg.min_quota_reserve_pct || 25)
                                            var i = vals.indexOf(cur)
                                            return i >= 0 ? i : 1
                                        }
                                        onActivated: if (lrn) lrn.setSettingInt("min_quota_reserve_pct", vals[currentIndex])
                                    }
                                }
                                Row {
                                    spacing: 6
                                    Text { text: "Günlük bütçe"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter }
                                    UiCombo { label: "Günlük bütçe"
                                        objectName: "researchDailyBudgetCombo"
                                        implicitWidth: 96
                                        enabled: Boolean(root.cfg.enabled)
                                        model: ["%5", "%10", "%15", "%20"]
                                        readonly property var vals: [5, 10, 15, 20]
                                        currentIndex: {
                                            var cur = Number(root.cfg.daily_quota_budget_pct || 10)
                                            var i = vals.indexOf(cur)
                                            return i >= 0 ? i : 1
                                        }
                                        onActivated: if (lrn) lrn.setSettingInt("daily_quota_budget_pct", vals[currentIndex])
                                    }
                                }
                                UiSwitch {
                                    objectName: "switchResearchIdleOnly"
                                    Layout.fillWidth: false
                                    enabled: Boolean(root.cfg.enabled)
                                    text: "Yalnız boştayken çalış (oyun ve yoğun yükte duraklat)"
                                    checked: Boolean(root.cfg.research_idle_only)
                                    onToggled: if (lrn) lrn.setSettingBool("research_idle_only", checked)
                                }
                                UiSwitch {
                                    objectName: "switchResearchGuiClosed"
                                    Layout.fillWidth: false
                                    enabled: Boolean(root.cfg.enabled)
                                    text: "Arayüz kapalıyken de çalışsın"
                                    checked: Boolean(root.cfg.research_allow_gui_closed)
                                    onToggled: if (lrn) lrn.setSettingBool("research_allow_gui_closed", checked)
                                }
                            }
                        }
                    }

                    // Açılabilir Teknik Ayrıntılar çekmecesi (varsayılan kapalı)
                    SurfaceCard {
                        Layout.fillWidth: true
                        implicitHeight: techOverviewCol.implicitHeight + 28
                        color: theme.surfaceAlt
                        ColumnLayout {
                            id: techOverviewCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                            spacing: 12

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 12
                                ColumnLayout {
                                    Layout.fillWidth: true; spacing: 2
                                    Text { Layout.fillWidth: true; text: "Teknik ayrıntılar ve güvenlik sınırları"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                    Text { Layout.fillWidth: true; text: "Yerel arama altyapısı, bütünlük doğrulaması ve kaynak sınırları"; color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                }
                                ActionButton {
                                    objectName: "overviewTechToggleBtn"
                                    compact: true; quiet: true
                                    text: root.overviewTechExpanded ? "Teknik ayrıntıları gizle" : "Teknik ayrıntıları göster"
                                    onClicked: root.overviewTechExpanded = !root.overviewTechExpanded
                                }
                            }

                            GridLayout {
                                objectName: "overviewTechDrawer"
                                visible: root.overviewTechExpanded
                                Layout.fillWidth: true
                                columns: root.width >= 820 ? 2 : 1
                                columnSpacing: 14; rowSpacing: 14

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
                                        { label: "Kota Koruma Kuralı", value: "Kota bilinmiyorsa model araştırması başlamaz" },
                                        { label: "24–48 Saatlik Gözlem", value: String(root.obsSummary.status_tr || "Hazır · Süre dolmadan sonuç üretilmez") }
                                    ]
                                }
                            }
                        }
                    }
                }
            }

            // =================================================================
            // SEKME 1: DENEYİMLER
            // =================================================================
            UiScrollView {
                id: episodesScroll
                Layout.fillWidth: true; Layout.fillHeight: true
                contentWidth: availableWidth
                ColumnLayout {
                    width: episodesScroll.availableWidth - 10
                    spacing: 12

                    EmptyState {
                        visible: root.episodesModel.length === 0
                        Layout.fillWidth: true; Layout.topMargin: 40
                        glyph: "logs"
                        text: "Henüz kaydedilmiş görev deneyimi yok."
                    }

                    Repeater {
                        model: root.episodesModel
                        delegate: SurfaceCard {
                            required property var modelData
                            Layout.fillWidth: true
                            implicitHeight: epCol.implicitHeight + 32
                            ColumnLayout {
                                id: epCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
                                spacing: 8
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 10
                                    Text {
                                        Layout.fillWidth: true
                                        text: String(modelData.goal_display_tr || modelData.goal_signature || "Görev")
                                        color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold
                                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                    Rectangle {
                                        implicitWidth: epPill.implicitWidth + 14; implicitHeight: 22; radius: 9
                                        readonly property color pillTone: root.outcomeTone(modelData.outcome_class)
                                        color: Qt.rgba(pillTone.r, pillTone.g, pillTone.b, 0.16)
                                        border.width: 1; border.color: Qt.rgba(pillTone.r, pillTone.g, pillTone.b, 0.45)
                                        Text { id: epPill; anchors.centerIn: parent; text: root.outcomeLabel(modelData.outcome_class); color: parent.pillTone; font.pixelSize: 11; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: "Kullanılan yöntem: " + String(modelData.method_summary_tr || "Doğrudan yanıt")
                                    color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 8
                                    Text {
                                        Layout.fillWidth: true
                                        text: String(modelData.provider_tr || "")
                                            + " · Süre: " + String(modelData.duration_tr || "—")
                                            + (modelData.user_corrected ? " · Düzeltmenizle güncellendi" : "")
                                            + (modelData.had_untrusted_input ? " · Dış içerik içerdi" : "")
                                            + " · " + String(modelData.created_tr || "")
                                        color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                    ActionButton {
                                        compact: true; quiet: true
                                        text: root.expandedEpisodeId === modelData.id ? "Ayrıntıyı gizle" : "Teknik ayrıntılar"
                                        onClicked: root.expandedEpisodeId = (root.expandedEpisodeId === modelData.id ? "" : modelData.id)
                                    }
                                    ActionButton {
                                        compact: true; tone: "danger"
                                        text: "Sil"
                                        onClicked: root.requestConfirm(
                                            "delete_episode",
                                            modelData.id,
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
                                    clip: true; radius: 8; color: theme.codeBg; border.width: 1; border.color: theme.borderSubtle
                                    Text {
                                        id: epTechTxt
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                        text: String(modelData.technical_details_tr || "")
                                        color: theme.textSecondary; font.family: "monospace"; font.pixelSize: 11
                                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // =================================================================
            // SEKME 2: DERSLER VE DÜZELTMELER
            // =================================================================
            ColumnLayout {
                Layout.fillWidth: true; Layout.fillHeight: true
                spacing: 12

                RowLayout {
                    Layout.fillWidth: true; spacing: 10
                    UiSearchField {
                        objectName: "lessonSearchField"
                        Layout.fillWidth: true
                        placeholderText: "Ders, düzeltme veya konu ara (Türkçe eş anlamlı destekli)..."
                        onTextChanged: if (lrn) lrn.setSearchQuery(text)
                    }
                    Flow {
                        spacing: 6
                        TabAction { text: "Tümü"; selected: lrn && lrn.lessonFilter === "all"; onClicked: if (lrn) lrn.setLessonFilter("all") }
                        TabAction { text: "Etkin"; selected: lrn && lrn.lessonFilter === "active"; onClicked: if (lrn) lrn.setLessonFilter("active") }
                        TabAction { text: "Bekleyen"; selected: lrn && lrn.lessonFilter === "candidate"; onClicked: if (lrn) lrn.setLessonFilter("candidate") }
                        TabAction { text: "Sabitli"; selected: lrn && lrn.lessonFilter === "pinned"; onClicked: if (lrn) lrn.setLessonFilter("pinned") }
                        TabAction { objectName: "filterStaleBtn"; text: root.countLabel("Eskiyen", root.cnt.lessons_stale); selected: lrn && lrn.lessonFilter === "stale"; onClicked: if (lrn) lrn.setLessonFilter("stale") }
                        TabAction { objectName: "filterArchivedBtn"; text: "Arşiv"; selected: lrn && lrn.lessonFilter === "archived"; onClicked: if (lrn) lrn.setLessonFilter("archived") }
                        TabAction { objectName: "filterQuarantinedBtn"; text: root.countLabel("Engellenen", root.cnt.lessons_quarantined); selected: lrn && lrn.lessonFilter === "quarantined"; onClicked: if (lrn) lrn.setLessonFilter("quarantined") }
                    }
                }

                // Güven yüzdelerinin anlamını açıklayan sade bilgi şeridi
                SurfaceCard {
                    objectName: "lessonConfidenceLegend"
                    Layout.fillWidth: true
                    implicitHeight: confLegendTxt.implicitHeight + 20
                    color: theme.surfaceAlt
                    border.color: theme.borderSubtle
                    Text {
                        id: confLegendTxt
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                        text: "Yaver kaynak güvenilirliği, güncellik ve doğrulanmış başarı kanıtlarına göre faydalı dersleri otomatik etkinleştirir; çelişkili veya eski bilgileri kendisi ayıklar. İstediğiniz dersi tek tıkla kapatabilir veya silebilirsiniz."
                        color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                }

                // Seçici temizlik: önce gerekçeli önizleme, sonra yedekli ve geri alınabilir arşivleme.
                SurfaceCard {
                    id: cleanupCard
                    objectName: "lessonCleanupCard"
                    Layout.fillWidth: true
                    implicitHeight: cleanupCol.implicitHeight + 20
                    color: theme.surfaceAlt
                    border.color: theme.borderSubtle
                    property var plan: lrn ? lrn.cleanupPreview : ({})
                    ColumnLayout {
                        id: cleanupCol
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                        spacing: 8
                        RowLayout {
                            Layout.fillWidth: true; spacing: 8
                            Text {
                                Layout.fillWidth: true
                                text: "Ders temizliği · silinmez, Arşiv'e taşınır ve her zaman geri alınabilir"
                                color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold
                                wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }
                            ActionButton {
                                objectName: "previewCleanupBtn"
                                compact: true; text: "Temizliği önizle"
                                onClicked: if (lrn) lrn.previewCleanup()
                            }
                            ActionButton {
                                objectName: "archiveAllLessonsBtn"
                                compact: true; quiet: true; tone: "danger"; text: "Tümünü arşivle"
                                onClicked: root.requestConfirm("archive_all_lessons", "", "Bütün dersleri arşivle",
                                    "Sabitlenen dersler ve araştırma bulguları dışındaki bütün dersler Arşiv'e taşınacak. Önce yedek alınır; Arşiv sekmesinden tek tek geri alınabilir.", false)
                            }
                        }
                        Flow {
                            Layout.fillWidth: true; spacing: 6
                            Repeater {
                                model: [["working_method", "Hızlı yöntemler"], ["alternative_strategy", "Alternatif yöntemler"], ["tool_error", "Araç hataları"], ["app_limitation", "Uygulama kısıtları"]]
                                delegate: ActionButton {
                                    objectName: "archiveCategoryBtn_" + modelData[0]
                                    compact: true; quiet: true
                                    text: modelData[1] + " · arşivle"
                                    onClicked: root.requestConfirm("archive_category", modelData[0], modelData[1] + " kategorisini arşivle",
                                        "Bu kategorideki sabitlenmemiş bütün dersler Arşiv'e taşınacak. Önce yedek alınır.", false)
                                }
                            }
                        }
                        Repeater {
                            model: (cleanupCard.plan && cleanupCard.plan.lessons) ? cleanupCard.plan.lessons : []
                            delegate: Text {
                                Layout.fillWidth: true
                                text: "• " + modelData.title + " — " + modelData.reason
                                color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }
                        }
                        Repeater {
                            model: (cleanupCard.plan && cleanupCard.plan.episodes) ? cleanupCard.plan.episodes : []
                            delegate: Text {
                                Layout.fillWidth: true
                                text: "• Deneyim: «" + modelData.goal + "» → sonraki mesaj «" + modelData.next_goal + "». " + modelData.reason
                                color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }
                        }
                        RowLayout {
                            visible: cleanupCard.plan && ((cleanupCard.plan.lessonCount || 0) + (cleanupCard.plan.episodeCount || 0)) > 0
                            spacing: 8
                            ActionButton {
                                objectName: "applyCleanupBtn"
                                compact: true; primary: true
                                text: "Yedek al ve uygula"
                                onClicked: if (lrn) lrn.applyCleanup()
                            }
                        }
                        Text {
                            visible: cleanupCard.plan && cleanupCard.plan.lessonCount === 0 && cleanupCard.plan.episodeCount === 0
                            text: "Temizlenecek kayıt bulunmadı."
                            color: theme.muted; font.pixelSize: 11; textFormat: Text.PlainText
                        }
                    }
                }

                UiScrollView {
                    id: lessonsScroll
                    Layout.fillWidth: true; Layout.fillHeight: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: lessonsScroll.availableWidth - 10
                        spacing: 12

                        EmptyState {
                            visible: root.lessonsModel.length === 0
                            Layout.fillWidth: true; Layout.topMargin: 40
                            glyph: "bulb"
                            text: "Bu filtrede gösterilecek ders bulunamadı."
                        }

                        Repeater {
                            model: root.lessonsModel
                            delegate: SurfaceCard {
                                required property var modelData
                                Layout.fillWidth: true
                                implicitHeight: lesCol.implicitHeight + 32
                                border.color: modelData.status === "quarantined"
                                    ? theme.dangerBorder
                                    : (modelData.is_unverified ? theme.warning : theme.border)
                                ColumnLayout {
                                    id: lesCol
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
                                    spacing: 8
                                    RowLayout {
                                        Layout.fillWidth: true; spacing: 8
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(modelData.display_title_tr || modelData.title_tr || "")
                                            color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold
                                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                        Rectangle {
                                            implicitWidth: stLbl.implicitWidth + 14; implicitHeight: 22; radius: 9
                                            readonly property color t: root.statusTone(modelData.status)
                                            color: Qt.rgba(t.r, t.g, t.b, 0.16)
                                            border.width: 1; border.color: Qt.rgba(t.r, t.g, t.b, 0.45)
                                            Text { id: stLbl; anchors.centerIn: parent; text: root.statusLabel(modelData.status); color: parent.t; font.pixelSize: 11; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                        }
                                        Rectangle {
                                            visible: modelData.status !== "quarantined"
                                            implicitWidth: confLbl.implicitWidth + 14; implicitHeight: 22; radius: 9
                                            readonly property color ct: root.toneColor(modelData.confidence_tone)
                                            color: Qt.rgba(ct.r, ct.g, ct.b, 0.14)
                                            border.width: 1; border.color: Qt.rgba(ct.r, ct.g, ct.b, 0.42)
                                            Text {
                                                id: confLbl
                                                anchors.centerIn: parent
                                                text: String(modelData.confidence_badge_tr || ("Güven %" + modelData.confidence_pct))
                                                color: parent.ct; font.pixelSize: 11; font.weight: Font.DemiBold; textFormat: Text.PlainText
                                            }
                                        }
                                        Rectangle {
                                            visible: Boolean(modelData.is_stale && modelData.stale_badge_tr)
                                            implicitWidth: staleLbl.implicitWidth + 14; implicitHeight: 22; radius: 9
                                            color: Qt.rgba(theme.warning.r, theme.warning.g, theme.warning.b, 0.16)
                                            border.width: 1; border.color: Qt.rgba(theme.warning.r, theme.warning.g, theme.warning.b, 0.48)
                                            Text {
                                                id: staleLbl
                                                anchors.centerIn: parent
                                                text: String(modelData.stale_badge_tr || "")
                                                color: theme.warning; font.pixelSize: 11; font.weight: Font.DemiBold; textFormat: Text.PlainText
                                            }
                                        }
                                    }

                                    // 3 net açıklama satırı: Ne öğrendi / Neden öğrendi / Gelecekte nasıl kullanacak
                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 5
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Ne öğrendi: " + String(modelData.what_learned_tr || modelData.lesson_tr || "")
                                            color: theme.text; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Neden öğrendi: " + String(modelData.why_learned_tr || "")
                                            color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Gelecekte nasıl kullanacak: " + String(modelData.how_used_tr || "")
                                            color: modelData.is_unverified ? theme.warning : theme.accentSoft
                                            font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                        Text {
                                            visible: modelData.status !== "quarantined" && Boolean(modelData.confidence_meaning_tr)
                                            Layout.fillWidth: true
                                            text: String(modelData.confidence_meaning_tr || "")
                                            color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                        Text {
                                            visible: modelData.status !== "quarantined" && Boolean(modelData.usage_summary_tr)
                                            Layout.fillWidth: true
                                            text: "Kullanım ve başarı: " + String(modelData.usage_summary_tr || "")
                                                + (modelData.is_stale && modelData.stale_reason_tr ? (" · " + String(modelData.stale_reason_tr)) : "")
                                            color: modelData.is_stale ? theme.warning : theme.muted
                                            font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                    }

                                    Text {
                                        visible: Boolean(modelData.quarantine_reason_plain_tr || modelData.quarantine_reason)
                                        Layout.fillWidth: true
                                        text: "Engellenme nedeni: " + String(modelData.quarantine_reason_plain_tr || modelData.quarantine_reason || "")
                                        color: theme.danger; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }

                                    RowLayout {
                                        Layout.fillWidth: true; spacing: 8
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Kaynak: " + String(modelData.provider_tr || "")
                                                + (modelData.pinned ? " · Sabitli" : (" · Güncellik %" + String(modelData.decay_pct || 0)))
                                                + " · " + String(modelData.updated_tr || "")
                                            color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                        ActionButton {
                                            compact: true; quiet: true
                                            text: root.expandedLessonId === modelData.id ? "Ayrıntıyı gizle" : "Kullanım ve ayrıntılar"
                                            onClicked: root.expandedLessonId = (root.expandedLessonId === modelData.id ? "" : modelData.id)
                                        }
                                        ActionButton {
                                            objectName: "editLessonBtn_" + modelData.id
                                            visible: modelData.status !== "quarantined"
                                            compact: true; quiet: true
                                            text: "Düzenle"
                                            onClicked: root.openEditLesson(modelData)
                                        }
                                        ActionButton {
                                            visible: modelData.status !== "quarantined"
                                            compact: true; quiet: true
                                            text: modelData.pinned ? "Sabitlemeyi Kaldır" : "Sabitle"
                                            onClicked: if (lrn) lrn.togglePinLesson(modelData.id, !modelData.pinned)
                                        }
                                        ActionButton {
                                            objectName: "restoreLessonBtn_" + modelData.id
                                            visible: modelData.status === "archived" || modelData.status === "deprecated"
                                            compact: true; quiet: true
                                            text: "Geri al"
                                            onClicked: if (lrn) lrn.setLessonStatus(modelData.id, "active")
                                        }
                                        ActionButton {
                                            visible: modelData.status === "candidate"
                                            compact: true; primary: true
                                            text: "Etkinleştir"
                                            onClicked: if (lrn) lrn.setLessonStatus(modelData.id, "active")
                                        }
                                        ActionButton {
                                            objectName: "toggleLessonBtn_" + modelData.id
                                            visible: modelData.status === "active" || modelData.status === "disabled"
                                            compact: true; quiet: true
                                            text: modelData.status === "active" ? "Devre Dışı Bırak" : "Etkinleştir"
                                            onClicked: if (lrn) lrn.toggleLessonEnabled(modelData.id, modelData.status !== "active")
                                        }
                                        PillSwitch {
                                            objectName: "lessonToggle_" + modelData.id
                                            visible: modelData.status === "active" || modelData.status === "disabled"
                                            checked: modelData.status === "active"
                                            onToggled: if (lrn) lrn.toggleLessonEnabled(modelData.id, checked)
                                        }
                                        ActionButton {
                                            objectName: "deleteLessonBtn_" + modelData.id
                                            compact: true; tone: "danger"
                                            text: "Sil"
                                            onClicked: root.requestConfirm(
                                                "delete_lesson",
                                                modelData.id,
                                                "Dersi kalıcı olarak sil",
                                                "Bu ders silinecek ve kendiliğinden geri gelmemesi için kalıcı olarak engellenecek.",
                                                true
                                            )
                                        }
                                    }
                                    Rectangle {
                                        visible: root.expandedLessonId === modelData.id
                                        Layout.fillWidth: true
                                        implicitHeight: lesDetailCol.implicitHeight + 16
                                        clip: true; radius: 8; color: theme.codeBg; border.width: 1; border.color: theme.borderSubtle
                                        ColumnLayout {
                                            id: lesDetailCol
                                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                            spacing: 6
                                            Text {
                                                visible: Boolean(modelData.usage_tasks && modelData.usage_tasks.length > 0)
                                                Layout.fillWidth: true
                                                text: "Kullanıldığı son görevler:"
                                                color: theme.text; font.pixelSize: 11; font.weight: Font.DemiBold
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
                                                        + " · " + String(modelData.tokens_tr || "—")
                                                        + " · " + String(modelData.created_tr || "")
                                                    color: theme.textSecondary; font.pixelSize: 11
                                                    wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                                }
                                            }
                                            Rectangle {
                                                visible: Boolean(modelData.usage_tasks && modelData.usage_tasks.length > 0)
                                                Layout.fillWidth: true; height: 1; color: theme.borderSubtle
                                            }
                                            Text {
                                                id: lesTechTxt
                                                Layout.fillWidth: true
                                                text: String(modelData.technical_details_tr || "")
                                                color: theme.textSecondary; font.family: "monospace"; font.pixelSize: 11
                                                wrapMode: Text.WordWrap; textFormat: Text.PlainText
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
            // SEKME 3: BECERİLER (Hazır Beceriler ve Sonradan Öğrenilenler)
            // =================================================================
            UiScrollView {
                id: skillsScroll
                objectName: "skillsScrollView"
                Layout.fillWidth: true; Layout.fillHeight: true
                contentWidth: availableWidth
                ColumnLayout {
                    width: skillsScroll.availableWidth - 10
                    spacing: 12

                    // Üst ayrım kartı: Hazır Beceriler vs Sonradan Öğrenilenler + ortam doğrulama bilgisi
                    SurfaceCard {
                        objectName: "skillsHeaderCard"
                        Layout.fillWidth: true
                        implicitHeight: skHeadCol.implicitHeight + 28
                        ColumnLayout {
                            id: skHeadCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                            spacing: 10

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10
                                Flow {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    TabAction {
                                        objectName: "subTabBundledSkills"
                                        text: root.countLabel("Hazır Beceriler", root.cnt.skills_bundled_total || 0)
                                        selected: root.skillSubTab === 0
                                        onClicked: root.skillSubTab = 0
                                    }
                                    TabAction {
                                        objectName: "subTabLearnedSkills"
                                        text: root.countLabel("Sonradan Öğrenilenler", root.cnt.skills_learned_total || 0)
                                        selected: root.skillSubTab === 1
                                        onClicked: root.skillSubTab = 1
                                    }
                                }
                                Rectangle {
                                    implicitWidth: envVerTxt.implicitWidth + 16
                                    implicitHeight: 24
                                    radius: 9
                                    readonly property bool isVer: Boolean(root.envSummary && root.envSummary.verified_on_current_os)
                                    readonly property color tc: isVer ? theme.success : theme.warning
                                    color: Qt.rgba(tc.r, tc.g, tc.b, 0.14)
                                    border.width: 1; border.color: Qt.rgba(tc.r, tc.g, tc.b, 0.40)
                                    Text {
                                        id: envVerTxt
                                        anchors.centerIn: parent
                                        text: String((root.envSummary && root.envSummary.verification_badge_tr) || "Linux beceri kütüphanesi")
                                        color: parent.tc
                                        font.pixelSize: 11; font.weight: Font.DemiBold
                                        textFormat: Text.PlainText
                                    }
                                }
                            }

                            Text {
                                Layout.fillWidth: true
                                text: root.skillSubTab === 0
                                    ? ("İlk kurulumdan itibaren hazır " + String(root.cnt.skills_bundled_active || 0) + "/" + String(root.cnt.skills_bundled_total || 0)
                                       + " temel Linux becerisi (" + String((root.envSummary && root.envSummary.distro_name) || "Linux")
                                       + " · " + String((root.envSummary && root.envSummary.pkg_manager) || "") + " için uyarlandı)"
                                       + ((root.cnt.skills_bundled_evolved || 0) > 0 ? (" · " + String(root.cnt.skills_bundled_evolved) + " beceri deneyimle geliştirildi") : ""))
                                    : "Yaver'in sizin gerçek kullanımınızdan, hata kurtarmalardan ve resmî kaynak araştırmalarından sonradan öğrendiği beceriler."
                                color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }

                            UiSearchField {
                                objectName: "skillsSearchField"
                                Layout.fillWidth: true
                                placeholderText: root.skillSubTab === 0 ? "Hazır becerilerde ara (ör. Photoshop, DNS, Steam, tema, yedek)..." : "Öğrenilen becerilerde ara..."
                                text: lrn ? String(lrn.skillSearchQuery || "") : ""
                                onTextEdited: if (lrn) lrn.setSkillSearchQuery(text)
                            }

                            Flow {
                                visible: root.skillSubTab === 0 && root.skillCategoriesModel.length > 0
                                Layout.fillWidth: true
                                spacing: 6
                                Repeater {
                                    model: root.skillCategoriesModel
                                    delegate: TabAction {
                                        required property var modelData
                                        objectName: "skillCat_" + String(modelData.key || "")
                                        text: String(modelData.label || "") + " (" + String(modelData.count || 0) + ")"
                                        selected: lrn ? (String(lrn.skillCategoryFilter || "all") === String(modelData.key || "")) : (String(modelData.key || "") === "all")
                                        onClicked: if (lrn) lrn.setSkillCategoryFilter(String(modelData.key || "all"))
                                    }
                                }
                            }
                        }
                    }

                    // --- Alt Sekme 0: HAZIR BECERİLER ---
                    EmptyState {
                        visible: root.skillSubTab === 0 && root.bundledSkillsModel.length === 0
                        Layout.fillWidth: true; Layout.topMargin: 28
                        glyph: "layers"
                        text: "Arama veya kategori filtresine uyan hazır beceri bulunamadı."
                    }

                    Repeater {
                        model: root.skillSubTab === 0 ? root.bundledSkillsModel : []
                        delegate: SurfaceCard {
                            required property var modelData
                            objectName: "bundledSkillCard_" + String(modelData.slug || "")
                            Layout.fillWidth: true
                            implicitHeight: bSkCol.implicitHeight + 30
                            border.color: Boolean(modelData.is_evolved) ? theme.accent : (modelData.status === "disabled" ? theme.borderSubtle : theme.border)
                            ColumnLayout {
                                id: bSkCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 15 }
                                spacing: 8
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 8
                                    ColumnLayout {
                                        Layout.fillWidth: true; spacing: 2
                                        Text {
                                            text: String(modelData.title_tr || "Hazır Beceri") + (Boolean(modelData.is_evolved) ? (" (v" + String(modelData.version || 2) + ")") : "")
                                            color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold
                                            wrapMode: Text.WordWrap; Layout.fillWidth: true; textFormat: Text.PlainText
                                        }
                                        Text {
                                            text: String(modelData.category_tr || "") + " · " + String(modelData.mode_tr || "") + " · Güven %" + String(modelData.confidence_pct || 0)
                                            color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; Layout.fillWidth: true; textFormat: Text.PlainText
                                        }
                                    }
                                    Rectangle {
                                        implicitWidth: bOrigTxt.implicitWidth + 12; implicitHeight: 22; radius: 8
                                        readonly property color tc: Boolean(modelData.is_evolved) ? theme.accent : theme.accentSoft
                                        color: Qt.rgba(tc.r, tc.g, tc.b, 0.14)
                                        border.width: 1; border.color: Qt.rgba(tc.r, tc.g, tc.b, 0.38)
                                        Text { id: bOrigTxt; anchors.centerIn: parent; text: String(modelData.origin_badge_tr || "Hazır Beceri"); color: parent.tc; font.pixelSize: 10; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                    }
                                    Rectangle {
                                        implicitWidth: bExecTxt.implicitWidth + 12; implicitHeight: 22; radius: 8
                                        readonly property bool isLocal: String(modelData.execution_mode || "") !== "ai_assisted"
                                        readonly property color tc: isLocal ? theme.success : theme.muted
                                        color: Qt.rgba(tc.r, tc.g, tc.b, 0.14)
                                        border.width: 1; border.color: Qt.rgba(tc.r, tc.g, tc.b, 0.35)
                                        Text { id: bExecTxt; anchors.centerIn: parent; text: parent.isLocal ? "Modelsiz (0 Kota)" : "Yapay Zekâ Destekli"; color: parent.tc; font.pixelSize: 10; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                    }
                                    PillSwitch {
                                        objectName: "bundledSkillToggle_" + String(modelData.slug || "")
                                        checked: modelData.status === "active"
                                        onToggled: if (lrn) lrn.setSkillEnabled(String(modelData.slug || ""), checked)
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: String(modelData.description_tr || "")
                                    color: theme.textSecondary; font.pixelSize: 13; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 8
                                    Text {
                                        Layout.fillWidth: true
                                        text: String(modelData.confidence_meaning_tr || "")
                                        color: Boolean(modelData.verified_on_current_os) ? theme.muted : theme.warning
                                        font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                    ActionButton {
                                        visible: Boolean(modelData.is_evolved)
                                        compact: true; quiet: true
                                        text: "Varsayılana Dön"
                                        onClicked: root.requestConfirm(
                                            "reset_bundled_skill",
                                            String(modelData.slug || ""),
                                            "Hazır beceriyi varsayılana döndür",
                                            "«" + String(modelData.title_tr || "") + "» üzerindeki deneyim geliştirmesi kaldırılıp uygulamayla gelen özgün sürüme dönülecek.",
                                            false
                                        )
                                    }
                                    ActionButton {
                                        compact: true; quiet: true
                                        text: root.expandedSkillSlug === modelData.slug ? "Ayrıntıyı gizle" : "Teknik ayrıntılar"
                                        onClicked: root.expandedSkillSlug = (root.expandedSkillSlug === modelData.slug ? "" : String(modelData.slug || ""))
                                    }
                                }
                                Rectangle {
                                    visible: root.expandedSkillSlug === modelData.slug
                                    Layout.fillWidth: true
                                    implicitHeight: bSkTechCol.implicitHeight + 20
                                    clip: true
                                    radius: 10; color: theme.codeBg; border.width: 1; border.color: theme.borderSubtle
                                    ColumnLayout {
                                        id: bSkTechCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 8
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(modelData.technical_details_tr || "")
                                            color: theme.accentSoft; font.family: "monospace"; font.pixelSize: 11
                                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                        Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle }
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(modelData.content_md || "")
                                            color: theme.textSecondary; font.family: "monospace"; font.pixelSize: 11
                                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // --- Alt Sekme 1: SONRADAN ÖĞRENİLENLER ---
                    EmptyState {
                        visible: root.skillSubTab === 1 && root.skillsModel.length === 0
                        Layout.fillWidth: true; Layout.topMargin: 28
                        glyph: "layers"
                        text: "Henüz sonradan öğrenilmiş yeni beceri yok. Hazır Linux becerilerine ek olarak, benzer görevler en az 3 kez doğrulanarak tamamlandığında Yaver yeni becerileri otomatik oluşturup etkinleştirir."
                    }

                    Repeater {
                        model: root.skillSubTab === 1 ? root.skillsModel : []
                        delegate: SurfaceCard {
                            required property var modelData
                            objectName: "learnedSkillCard_" + String(modelData.slug || "")
                            Layout.fillWidth: true
                            implicitHeight: skCol.implicitHeight + 32
                            border.color: !modelData.integrity_ok ? theme.dangerBorder : (modelData.needs_revalidation ? theme.warning : theme.border)
                            ColumnLayout {
                                id: skCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
                                spacing: 10
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 10
                                    ColumnLayout {
                                        Layout.fillWidth: true; spacing: 2
                                        Text { text: String(modelData.title_tr || "Beceri") + " (Sürüm " + String(modelData.version || 1) + ")"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; Layout.fillWidth: true; textFormat: Text.PlainText }
                                        Text { text: "Sonradan öğrenildi · İzin seviyesi: " + String(modelData.mode_tr || "") + " · Güven %" + String(modelData.confidence_pct || 0); color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; Layout.fillWidth: true; textFormat: Text.PlainText }
                                    }
                                    Rectangle {
                                        implicitWidth: skSt.implicitWidth + 14; implicitHeight: 22; radius: 9
                                        readonly property color t: root.statusTone(modelData.status)
                                        color: Qt.rgba(t.r, t.g, t.b, 0.16)
                                        border.width: 1; border.color: Qt.rgba(t.r, t.g, t.b, 0.45)
                                        Text { id: skSt; anchors.centerIn: parent; text: root.statusLabel(modelData.status); color: parent.t; font.pixelSize: 11; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                    }
                                    PillSwitch {
                                        objectName: "skillToggle_" + modelData.slug
                                        visible: modelData.status === "active" || modelData.status === "disabled"
                                        enabled: Boolean(modelData.integrity_ok)
                                        checked: modelData.status === "active"
                                        onToggled: if (lrn) lrn.setSkillEnabled(modelData.slug, checked)
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: String(modelData.description_tr || "")
                                    color: theme.textSecondary; font.pixelSize: 13; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                                Text {
                                    visible: Boolean(modelData.confidence_meaning_tr)
                                    Layout.fillWidth: true
                                    text: String(modelData.confidence_meaning_tr || "")
                                    color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                                Text {
                                    visible: Boolean(modelData.needs_revalidation && modelData.revalidation_reason_tr)
                                    Layout.fillWidth: true
                                    text: "Yeniden değerlendirme uyarısı: " + String(modelData.revalidation_reason_tr || "")
                                    color: theme.warning; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 8
                                    Text {
                                        Layout.fillWidth: true
                                        text: modelData.integrity_ok ? "Güvenlik ve dosya bütünlüğü doğrulandı" : "Dosya bütünlüğü bozuk — otomatik devre dışı"
                                        color: modelData.integrity_ok ? theme.success : theme.danger
                                        font.pixelSize: 12; textFormat: Text.PlainText
                                    }
                                    ActionButton {
                                        compact: true; quiet: true
                                        text: root.expandedSkillSlug === modelData.slug ? "Ayrıntıyı gizle" : "Teknik ayrıntılar"
                                        onClicked: root.expandedSkillSlug = (root.expandedSkillSlug === modelData.slug ? "" : modelData.slug)
                                    }
                                    ActionButton {
                                        objectName: "approveSkillBtn_" + modelData.slug
                                        visible: modelData.status === "candidate" && Boolean(modelData.integrity_ok)
                                        compact: true; accentFill: true; consent: true
                                        text: "Beceriyi Onayla"
                                        onClicked: root.requestConfirm(
                                            "approve_skill",
                                            modelData.slug,
                                            "Öğrenilmiş beceriyi etkinleştir",
                                            "«" + modelData.title_tr + "» becerisi Codex ve Gemini için yol gösterici rehber olarak etkinleştirilecek. Güvenlik ve onay kurallarını değiştiremez.",
                                            false
                                        )
                                    }
                                    ActionButton {
                                        compact: true; tone: "danger"
                                        text: "Sil"
                                        onClicked: root.requestConfirm("delete_skill", modelData.slug, "Beceriyi sil", "Bu beceri ve yönerge dosyası kalıcı olarak silinecek.", true)
                                    }
                                }
                                Rectangle {
                                    visible: root.expandedSkillSlug === modelData.slug
                                    Layout.fillWidth: true
                                    implicitHeight: skTechCol.implicitHeight + 20
                                    clip: true
                                    radius: 10; color: theme.codeBg; border.width: 1; border.color: theme.borderSubtle
                                    ColumnLayout {
                                        id: skTechCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 8
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(modelData.technical_details_tr || "")
                                            color: theme.accentSoft; font.family: "monospace"; font.pixelSize: 11
                                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                        Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle }
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(modelData.content_md || "")
                                            color: theme.textSecondary; font.family: "monospace"; font.pixelSize: 11
                                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // =================================================================
            // SEKME 4: PROFİLLER (UYGULAMA HIZI VE NORMAL SİSTEM DAVRANIŞI)
            // =================================================================
            UiScrollView {
                id: profilesScroll
                Layout.fillWidth: true; Layout.fillHeight: true
                contentWidth: availableWidth
                ColumnLayout {
                    width: profilesScroll.availableWidth - 10
                    spacing: 14

                    RowLayout {
                        Layout.fillWidth: true
                        Text {
                            Layout.fillWidth: true
                            text: "Yeterli ölçüm toplanmadan erken normal davranış sonucu üretilmez."
                            color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                        ActionButton {
                            objectName: "profilesTechToggleBtn"
                            compact: true; quiet: true
                            text: root.profilesTechExpanded ? "Teknik ayrıntıları gizle" : "Teknik ayrıntıları göster"
                            onClicked: root.profilesTechExpanded = !root.profilesTechExpanded
                        }
                    }

                    GridLayout {
                        Layout.fillWidth: true
                        columns: root.width >= 900 ? 2 : 1
                        columnSpacing: 14; rowSpacing: 14

                        // Uygulama Hız Profilleri
                        SurfaceCard {
                            Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
                            implicitHeight: deskCol.implicitHeight + 36
                            ColumnLayout {
                                id: deskCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 18 }
                                spacing: 12
                                RowLayout {
                                    Layout.fillWidth: true
                                    Text { Layout.fillWidth: true; text: "Uygulama Hız Profilleri"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                    ActionButton {
                                        compact: true; quiet: true; text: "Sıfırla"
                                        onClicked: root.requestConfirm("reset_desktop", "", "Uygulama hız profillerini sıfırla", "Eski ölçümler önce yedeğe alınır; Yaver yeni başlangıç ölçümüyle baştan öğrenir.", true)
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: "Her uygulama için en hızlı ve en az ekran görüntüsü isteyen kontrol yöntemi önceliklendirilir; ekran izinleri ve onay sınırları değişmez."
                                    color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                                EmptyState { visible: root.desktopProfilesModel.length === 0; Layout.fillWidth: true; glyph: "gauge"; text: "Henüz uygulama profili oluşmadı." }
                                Repeater {
                                    model: root.desktopProfilesModel
                                    delegate: Rectangle {
                                        required property var modelData
                                        Layout.fillWidth: true; implicitHeight: dpRow.implicitHeight + 16
                                        radius: 10; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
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
                                                    font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText
                                                }
                                            }
                                            Text {
                                                Layout.fillWidth: true
                                                text: String(modelData.summary_tr || "")
                                                color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                            }
                                            Text {
                                                visible: root.profilesTechExpanded
                                                Layout.fillWidth: true
                                                text: String(modelData.technical_details_tr || "")
                                                color: theme.muted; font.family: "monospace"; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                            }
                                        }
                                    }
                                }
                            }
                        }

                        // Sistemin Normal Davranışı Profilleri
                        SurfaceCard {
                            Layout.fillWidth: true; Layout.alignment: Qt.AlignTop
                            implicitHeight: guardCol.implicitHeight + 36
                            ColumnLayout {
                                id: guardCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 18 }
                                spacing: 12
                                RowLayout {
                                    Layout.fillWidth: true
                                    Text { Layout.fillWidth: true; text: "Sistemin Normal Davranışı"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                    ActionButton {
                                        compact: true; quiet: true; text: "Sıfırla"
                                        onClicked: root.requestConfirm("reset_guardian", "", "Sistem profillerini sıfırla", "İş yüküne göre öğrenilmiş tüm normal sıcaklık ve kaynak aralıkları sıfırlanacak.", true)
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: "Tamamen cihazınızda yerel olarak hesaplanır. Kritik sıcaklık tavanları, güvenlik kuralları ve izinler asla gevşetilmez."
                                    color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                                EmptyState { visible: root.guardianProfilesModel.length === 0; Layout.fillWidth: true; glyph: "shield"; text: "Henüz normal davranış profili oluşmadı." }
                                Repeater {
                                    model: root.guardianProfilesModel
                                    delegate: Rectangle {
                                        required property var modelData
                                        Layout.fillWidth: true; implicitHeight: gpRow.implicitHeight + 16
                                        radius: 10; color: theme.surfaceAlt
                                        border.width: 1; border.color: modelData.drift_flagged ? theme.dangerBorder : theme.borderSubtle
                                        ColumnLayout {
                                            id: gpRow
                                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                            spacing: 4
                                            RowLayout {
                                                Layout.fillWidth: true
                                                Text { Layout.fillWidth: true; text: String(modelData.metric_label_tr || modelData.metric_key) + " · " + String(modelData.workload_label_tr || modelData.workload_mode); color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                                Text {
                                                    text: String(modelData.normal_summary_tr || "Öğrenme devam ediyor")
                                                    color: modelData.drift_flagged ? theme.danger : (modelData.ready ? theme.success : theme.warning)
                                                    font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText
                                                }
                                            }
                                            Text {
                                                Layout.fillWidth: true
                                                text: String(modelData.progress_tr || ("Ölçüm sayısı: " + modelData.sample_count + " · Son güncelleme: " + modelData.updated_tr))
                                                color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                            }
                                            Text {
                                                visible: root.profilesTechExpanded
                                                Layout.fillWidth: true
                                                text: String(modelData.technical_details_tr || "")
                                                color: theme.muted; font.family: "monospace"; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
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
            // SEKME 5: GELİŞTİRME ÖNERİLERİ, ARAŞTIRMA GEÇMİŞİ VE KORUMA KAYITLARI
            // =================================================================
            UiScrollView {
                id: proposalsScroll
                Layout.fillWidth: true; Layout.fillHeight: true
                contentWidth: availableWidth
                ColumnLayout {
                    width: proposalsScroll.availableWidth - 10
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
                            color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                    }

                    Text { text: "Bekleyen ve Doğrulanmış Geliştirme Önerileri (" + root.proposalsModel.length + ")"; color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold; textFormat: Text.PlainText }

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
                            implicitHeight: prCol.implicitHeight + 32
                            ColumnLayout {
                                id: prCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
                                spacing: 8
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 10
                                    Text { Layout.fillWidth: true; text: String(modelData.title_tr || ""); color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                    Rectangle {
                                        implicitWidth: prSt.implicitWidth + 14; implicitHeight: 22; radius: 9
                                        readonly property color t: root.statusTone(modelData.status)
                                        color: Qt.rgba(t.r, t.g, t.b, 0.16)
                                        border.width: 1; border.color: Qt.rgba(t.r, t.g, t.b, 0.45)
                                        Text { id: prSt; anchors.centerIn: parent; text: String(modelData.status_tr || root.statusLabel(modelData.status)); color: parent.t; font.pixelSize: 11; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                    }
                                }
                                // 4 net sade Türkçe açıklama: Ne bulundu / Faydası / Riski / Yapılacak işlem
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 5
                                    Text { Layout.fillWidth: true; text: "Ne bulundu: " + String(modelData.finding_tr || modelData.summary_tr || ""); color: theme.text; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                    Text { Layout.fillWidth: true; text: "Beklenen fayda: " + String(modelData.benefit_tr || ""); color: theme.accentSoft; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                    Text { Layout.fillWidth: true; text: "Risk ve güvenlik: " + String(modelData.risk_tr || ""); color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                    Text { Layout.fillWidth: true; text: "Yapılacak işlem: " + String(modelData.action_plan_tr || ""); color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                    Text { Layout.fillWidth: true; text: String(modelData.tests_plain_tr || ""); color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                }
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 8
                                    ActionButton {
                                        compact: true; quiet: true
                                        text: root.expandedProposalId === modelData.id ? "Teknik ayrıntıyı gizle" : "Teknik ayrıntılar ve kod farkı"
                                        onClicked: root.expandedProposalId = (root.expandedProposalId === modelData.id ? "" : modelData.id)
                                    }
                                    Item { Layout.fillWidth: true }
                                    ActionButton {
                                        objectName: "applyProposalBtn_" + modelData.id
                                        visible: modelData.status === "verified_awaiting_owner"
                                        compact: true; accentFill: true; consent: true
                                        text: "Onayla ve Uygula"
                                        onClicked: root.requestConfirm(
                                            "apply_proposal",
                                            modelData.id,
                                            "Doğrulanmış iyileştirme önerisini uygula",
                                            "Bu öneri yalıtılmış ortam testlerinden geçti. Uygulamadan önce tek tıkla geri alma yedeği saklanacak.",
                                            false
                                        )
                                    }
                                    ActionButton {
                                        visible: modelData.status === "verified_awaiting_owner"
                                        compact: true; quiet: true
                                        text: "Reddet"
                                        onClicked: if (lrn) lrn.actOnProposal(modelData.id, "reject")
                                    }
                                    ActionButton {
                                        visible: modelData.status === "applied"
                                        compact: true; tone: "danger"
                                        text: "Önceki Sürüme Geri Dön"
                                        onClicked: root.requestConfirm("rollback_proposal", modelData.id, "Öneriyi geri al", "Uygulanan değişiklik saklanan yedekle önceki sürüme döndürülecek.", true)
                                    }
                                }
                                Rectangle {
                                    visible: root.expandedProposalId === modelData.id
                                    Layout.fillWidth: true
                                    implicitHeight: prTechCol.implicitHeight + 20
                                    clip: true
                                    radius: 10; color: theme.codeBg; border.width: 1; border.color: theme.borderSubtle
                                    ColumnLayout {
                                        id: prTechCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 8
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(modelData.technical_details_tr || "")
                                            color: theme.accentSoft; font.family: "monospace"; font.pixelSize: 11
                                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                        Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle }
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(modelData.diff_text || "(kod farkı yok)")
                                            color: theme.textSecondary; font.family: "monospace"; font.pixelSize: 11
                                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                    }
                                }
                            }
                        }
                    }

                    // GERÇEK ARAŞTIRMA GEÇMİŞİ VE SONUÇLARI (koruma kontrollerinden ayrı)
                    Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; Layout.topMargin: 6 }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        Text {
                            Layout.fillWidth: true
                            text: "Gerçek Araştırma Geçmişi ve Sonuçlar (" + root.researchRunsModel.length + ")"
                            color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold; textFormat: Text.PlainText
                        }
                        ActionButton {
                            objectName: "clearResearchRunsBtn"
                            visible: root.researchRunsModel.length > 0
                            compact: true; quiet: true; glyph: "trash"
                            text: "Araştırma Geçmişini Temizle"
                            onClicked: root.requestConfirm(
                                "clear_research_history",
                                "research",
                                "Araştırma geçmişini temizle",
                                "Tüm gerçek araştırma geçmişi kayıtları kalıcı olarak silinecek. Öğrenilen dersler ve geliştirme önerileri korunur.",
                                true
                            )
                        }
                    }

                    EmptyState {
                        visible: root.researchRunsModel.length === 0
                        Layout.fillWidth: true
                        glyph: "bulb"
                        text: "Henüz tamamlanmış veya denenmiş gerçek bir araştırma kaydı yok."
                    }

                    Repeater {
                        objectName: "researchRunsRepeater"
                        model: root.researchRunsModel
                        delegate: SurfaceCard {
                            required property var modelData
                            Layout.fillWidth: true
                            implicitHeight: rRunCol.implicitHeight + 28
                            ColumnLayout {
                                id: rRunCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                                spacing: 6
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 8
                                    Text { Layout.fillWidth: true; text: String(modelData.topic_title_tr || ""); color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                    Rectangle {
                                        implicitWidth: rStLbl.implicitWidth + 14; implicitHeight: 22; radius: 9
                                        readonly property color t: root.statusTone(modelData.status)
                                        color: Qt.rgba(t.r, t.g, t.b, 0.16)
                                        border.width: 1; border.color: Qt.rgba(t.r, t.g, t.b, 0.45)
                                        Text { id: rStLbl; anchors.centerIn: parent; text: String(modelData.status_tr || root.statusLabel(modelData.status)); color: parent.t; font.pixelSize: 11; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: String(modelData.result_plain_tr || modelData.summary_tr || modelData.pause_reason_tr || "")
                                    color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                                Text {
                                    Layout.fillWidth: true
                                    visible: Boolean(modelData.compatibility_tr || modelData.license_name || modelData.security_risk_tr)
                                    text: "Uyumluluk: " + String(modelData.compatibility_tr || "—")
                                        + " · Lisans: " + String(modelData.license_name || "—")
                                        + " · Güvenlik riski: " + String(modelData.security_risk_tr || "—")
                                    color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 8
                                    Text {
                                        Layout.fillWidth: true
                                        text: String(modelData.created_tr || "")
                                            + " · Sistem durumu: " + String(modelData.workload_tr || "")
                                            + (modelData.learned_count > 0 ? " · Öğrenilen: " + modelData.learned_count + " etkin ders" : "")
                                        color: theme.subtle; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                    ActionButton {
                                        visible: Boolean(modelData.first_source_url && modelData.first_source_url.indexOf("https://") === 0)
                                        compact: true; quiet: true
                                        text: "↗ Kaynağı aç"
                                        onClicked: Qt.openUrlExternally(modelData.first_source_url)
                                    }
                                    ActionButton {
                                        compact: true; quiet: true
                                        text: root.expandedResearchId === modelData.id ? "Ayrıntıyı gizle" : "Teknik ayrıntılar"
                                        onClicked: root.expandedResearchId = (root.expandedResearchId === modelData.id ? "" : modelData.id)
                                    }
                                    ActionButton {
                                        objectName: "deleteResearchRunBtn_" + modelData.id
                                        compact: true; tone: "danger"
                                        text: "Sil"
                                        onClicked: root.requestConfirm(
                                            "delete_research_run",
                                            modelData.id,
                                            "Araştırma kaydını sil",
                                            "Bu araştırma kaydı geçmişten kalıcı olarak silinecek.",
                                            true
                                        )
                                    }
                                }
                                Rectangle {
                                    visible: root.expandedResearchId === modelData.id
                                    Layout.fillWidth: true
                                    implicitHeight: rTechTxt.implicitHeight + 16
                                    clip: true; radius: 8; color: theme.codeBg; border.width: 1; border.color: theme.borderSubtle
                                    Text {
                                        id: rTechTxt
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                        text: String(modelData.technical_details_tr || "")
                                        color: theme.textSecondary; font.family: "monospace"; font.pixelSize: 11
                                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                }
                            }
                        }
                    }

                    // KORUMA VE DURAKLATMA KONTROLLERİ (gerçek araştırmalardan ayrı, tekrarlananlar birleştirilmiş)
                    Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; Layout.topMargin: 6 }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 2
                            Text {
                                text: "Koruma ve Duraklatma Kontrolleri (" + root.researchGuardModel.length + ")"
                                color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold; textFormat: Text.PlainText
                            }
                            Text {
                                Layout.fillWidth: true
                                text: "Oyun, yoğun kullanım veya kota sınırı nedeniyle araştırmanın ertelendiği kontroller burada birleştirilerek gösterilir."
                                color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }
                        }
                        ActionButton {
                            objectName: "clearGuardEventsBtn"
                            visible: root.researchGuardModel.length > 0
                            compact: true; quiet: true; glyph: "trash"
                            text: "Koruma Kayıtlarını Temizle"
                            onClicked: root.requestConfirm(
                                "clear_research_history",
                                "guard",
                                "Koruma ve duraklatma kayıtlarını temizle",
                                "Tekrarlanan duraklatma ve koruma kontrolü kayıtlarının tamamı geçmişten silinecek. Gerçek araştırma sonuçları korunur.",
                                true
                            )
                        }
                    }

                    EmptyState {
                        visible: root.researchGuardModel.length === 0
                        Layout.fillWidth: true
                        glyph: "shield"
                        text: "Kayıtlı duraklatma veya koruma kontrolü bulunmuyor."
                    }

                    Repeater {
                        objectName: "researchGuardRepeater"
                        model: root.researchGuardModel
                        delegate: SurfaceCard {
                            required property var modelData
                            Layout.fillWidth: true
                            implicitHeight: gRunCol.implicitHeight + 26
                            color: theme.surfaceAlt
                            ColumnLayout {
                                id: gRunCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 13 }
                                spacing: 6
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 8
                                    Text {
                                        Layout.fillWidth: true
                                        text: String(modelData.title_tr || "Araştırma duraklatıldı")
                                        color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                    Rectangle {
                                        visible: Number(modelData.repeat_count || 1) > 1
                                        implicitWidth: repLbl.implicitWidth + 12; implicitHeight: 22; radius: 9
                                        color: Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.14)
                                        border.width: 1; border.color: theme.accentBorder
                                        Text { id: repLbl; anchors.centerIn: parent; text: String(modelData.repeat_count) + " kez"; color: theme.accent; font.pixelSize: 11; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                    }
                                    Rectangle {
                                        implicitWidth: gStLbl.implicitWidth + 14; implicitHeight: 22; radius: 9
                                        readonly property color t: root.statusTone(modelData.status)
                                        color: Qt.rgba(t.r, t.g, t.b, 0.16)
                                        border.width: 1; border.color: Qt.rgba(t.r, t.g, t.b, 0.45)
                                        Text { id: gStLbl; anchors.centerIn: parent; text: String(modelData.status_tr || "Duraklatıldı"); color: parent.t; font.pixelSize: 11; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: String(modelData.reason_plain_tr || "")
                                    color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 8
                                    Text {
                                        Layout.fillWidth: true
                                        text: String(modelData.time_span_tr || modelData.created_tr || "")
                                        color: theme.subtle; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                    ActionButton {
                                        compact: true; quiet: true
                                        text: root.expandedGuardId === modelData.id ? "Ayrıntıyı gizle" : "Teknik ayrıntılar"
                                        onClicked: root.expandedGuardId = (root.expandedGuardId === modelData.id ? "" : modelData.id)
                                    }
                                    ActionButton {
                                        objectName: "deleteGuardGroupBtn_" + modelData.id
                                        compact: true; tone: "danger"
                                        text: "Sil"
                                        onClicked: root.requestConfirm(
                                            "delete_research_group",
                                            String(modelData.merged_ids_csv || modelData.id),
                                            "Koruma kaydını sil",
                                            Number(modelData.repeat_count || 1) > 1
                                                ? ("Birleştirilen " + modelData.repeat_count + " duraklatma kaydı geçmişten silinecek.")
                                                : "Bu koruma kontrolü kaydı geçmişten silinecek.",
                                            true
                                        )
                                    }
                                }
                                Rectangle {
                                    visible: root.expandedGuardId === modelData.id
                                    Layout.fillWidth: true
                                    implicitHeight: gTechTxt.implicitHeight + 16
                                    clip: true; radius: 8; color: theme.codeBg; border.width: 1; border.color: theme.borderSubtle
                                    Text {
                                        id: gTechTxt
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                        text: String(modelData.technical_details_tr || "")
                                        color: theme.textSecondary; font.family: "monospace"; font.pixelSize: 11
                                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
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

    // Ders düzenleme penceresi (güvenlik kuralı / yetki yükseltme denetimiyle)
    UiDialog {
        id: editLessonDialog
        objectName: "editLessonDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        title: "Dersi Düzenle"
        hasActions: true
        glyph: "bulb"
        confirmText: "Kaydet"
        preferredWidth: 560
        contentItem: ColumnLayout {
            spacing: 10
            Text {
                Layout.fillWidth: true
                text: "Başlık"
                color: theme.textSecondary; font.pixelSize: 12; font.weight: Font.Medium
                textFormat: Text.PlainText
            }
            SettingInput {
                id: editLessonTitleField
                objectName: "editLessonTitleField"
                Layout.fillWidth: true
                text: root.editingLessonTitle
                placeholderText: "Ders başlığı..."
                onTextEdited: root.editingLessonTitle = text
            }
            Text {
                Layout.fillWidth: true
                text: "Ders açıklaması"
                color: theme.textSecondary; font.pixelSize: 12; font.weight: Font.Medium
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
                text: "Güvenlik sınırı: Öğrenme dersleri güvenlik kurallarını, onay sınırlarını veya kullanıcı yetkilerini değiştiremez."
                color: theme.muted; font.pixelSize: 11; wrapMode: Text.WordWrap; textFormat: Text.PlainText
            }
        }
        onAccepted: {
            if (lrn && root.editingLessonId.length > 0) {
                lrn.editLesson(root.editingLessonId, root.editingLessonTitle, root.editingLessonBody)
            }
        }
    }
}

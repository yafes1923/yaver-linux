import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

// What was learned, and what comes with Yaver. Shown by LearningCenterPage, whose `root`, `lrn` and `theme` it uses.
ColumnLayout {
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
                    Text { Layout.fillWidth: true; text: method.modelData.title; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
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
                    Text { Layout.fillWidth: true; text: "Nasıl denetler: " + method.modelData.check; color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                    Text { Layout.fillWidth: true; text: method.modelData.group + " · " + method.modelData.tested; color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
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

        TabAction { chip: true; text: "Tümü"; selected: lrn && lrn.lessonFilter === "all"; onClicked: if (lrn) lrn.setLessonFilter("all") }
        TabAction { chip: true; text: "Etkin"; selected: lrn && lrn.lessonFilter === "active"; onClicked: if (lrn) lrn.setLessonFilter("active") }
        TabAction { chip: true; text: "Bekleyen"; selected: lrn && lrn.lessonFilter === "candidate"; onClicked: if (lrn) lrn.setLessonFilter("candidate") }
        TabAction { chip: true; text: "Korunan / Sabitli"; selected: lrn && lrn.lessonFilter === "pinned"; onClicked: if (lrn) lrn.setLessonFilter("pinned") }
        TabAction { chip: true; objectName: "filterStaleBtn"; text: root.countLabel("Eskiyen", root.cnt.lessons_stale); selected: lrn && lrn.lessonFilter === "stale"; onClicked: if (lrn) lrn.setLessonFilter("stale") }
        TabAction { chip: true; objectName: "filterArchivedBtn"; text: "Arşiv"; selected: lrn && lrn.lessonFilter === "archived"; onClicked: if (lrn) lrn.setLessonFilter("archived") }
        TabAction { chip: true; objectName: "filterQuarantinedBtn"; text: root.countLabel("Engellenen", root.cnt.lessons_quarantined); selected: lrn && lrn.lessonFilter === "quarantined"; onClicked: if (lrn) lrn.setLessonFilter("quarantined") }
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
                    font.pixelSize: 12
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
                // Counted, not listed: a change updates the texts of the cards instead of building all of them again.
                model: root.lessonsModel.length
                delegate: SurfaceCard {
                    id: lessonCard
                    required property int index
                    readonly property var modelData: root.lessonsModel[index] || ({})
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
                                    font.pixelSize: 12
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
                                    font.pixelSize: 12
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
                                font.pixelSize: 12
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
                            font.pixelSize: 12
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
                                    font.pixelSize: 12
                                    font.weight: Font.Medium
                                    wrapMode: Text.WordWrap
                                    textFormat: Text.PlainText
                                }

                                Text {
                                    visible: Boolean(modelData.token_stats_tr)
                                    Layout.fillWidth: true
                                    text: "Token istatistikleri: " + String(modelData.token_stats_tr || "")
                                    color: theme.textSecondary
                                    font.pixelSize: 12
                                    wrapMode: Text.WordWrap
                                    textFormat: Text.PlainText
                                }

                                Text {
                                    visible: Boolean(modelData.usage_tasks && modelData.usage_tasks.length > 0)
                                    Layout.fillWidth: true
                                    text: "Yöntem geçmişi ve token kullanımı:"
                                    color: theme.text
                                    font.pixelSize: 12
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
                                        font.pixelSize: 12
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
                                    font.pixelSize: 12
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

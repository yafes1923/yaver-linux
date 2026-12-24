import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

// Overview of learning. Shown by LearningCenterPage, whose `root`, `lrn` and `theme` it uses.
UiScrollView {
    id: overviewScroll
    objectName: "overviewScrollView"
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
                                    font.pixelSize: 18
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
                                        font.pixelSize: 12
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
                            compact: true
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
                            font.pixelSize: 12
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
                            Text { text: "Hız ve Süre Farkı"; color: theme.muted; font.pixelSize: 12; font.weight: Font.Medium; textFormat: Text.PlainText }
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
                                font.pixelSize: 12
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
                            Text { text: "İlk Denemede Başarı"; color: theme.muted; font.pixelSize: 12; font.weight: Font.Medium; textFormat: Text.PlainText }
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
                                font.pixelSize: 12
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
                            Text { text: "Kota ve Token Farkı"; color: theme.muted; font.pixelSize: 12; font.weight: Font.Medium; textFormat: Text.PlainText }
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
                                font.pixelSize: 12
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
                            Text { text: "Eskiyen / Kullanılmayan"; color: theme.muted; font.pixelSize: 12; font.weight: Font.Medium; textFormat: Text.PlainText }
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
                                font.pixelSize: 12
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
                        font.pixelSize: 12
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
                                    font.pixelSize: 12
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
                                    font.pixelSize: 12
                                    wrapMode: Text.WordWrap
                                    textFormat: Text.PlainText
                                }
                                Text {
                                    visible: Boolean(modelData.complexity_mismatch)
                                    Layout.fillWidth: true
                                    text: String(modelData.comparability_tr || "")
                                    color: theme.warning
                                    font.pixelSize: 12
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
            font.pixelSize: 12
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
                                text: String(modelData.title_tr || modelData.display_title_tr || modelData.summary_tr || "")
                                color: theme.text
                                font.pixelSize: 13
                                font.weight: Font.DemiBold
                                wrapMode: Text.WordWrap
                                textFormat: Text.PlainText
                            }
                            Text {
                                objectName: "recentHighlightContent"
                                visible: text.length > 0
                                Layout.fillWidth: true
                                text: String(modelData.plain_what_learned_tr || modelData.what_learned_tr || "")
                                color: theme.textSecondary
                                font.pixelSize: 12
                                wrapMode: Text.WordWrap
                                textFormat: Text.PlainText
                            }
                            Text {
                                visible: Boolean(modelData.learned_at_tr)
                                Layout.fillWidth: true
                                text: "Öğrenildi: " + String(modelData.learned_at_tr || "")
                                color: theme.muted
                                font.pixelSize: 12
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
                        font.pixelSize: 15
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
                    font.pixelSize: 12
                    wrapMode: Text.WordWrap
                    textFormat: Text.PlainText
                }
            }
        }
    }
}

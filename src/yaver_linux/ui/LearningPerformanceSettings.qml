import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

// Settings > Öğrenme ve Performans, shown by SettingsPage (`settings`).
ColumnLayout {
    id: learningPerfRoot
    objectName: "learningPerformanceSettings"
    width: parent ? parent.width : 0
    spacing: 12

    ActionButton {
        text: "Yaver ile incele"
        quiet: true
        enabled: !backend.busy
        onClicked: backend.inspectAppContext("learning", "performance")
    }

    readonly property var prefs: settings.learningPrefs || ({})
    readonly property string stateKey: {
        if (settings.lrn && typeof settings.lrn.learningState === "string" && settings.lrn.learningState.length > 0)
            return settings.lrn.learningState
        if (Boolean(prefs.manualPaused) || (settings.lrn && Boolean(settings.lrn.learningManualPaused)))
            return "manually_paused"
        if (prefs.autoEnabled === false || (settings.lrn && settings.lrn.learningAutoEnabled === false))
            return "manually_off"
        return "active"
    }
    readonly property string stateLabel: {
        if (settings.lrn && typeof settings.lrn.learningStateLabelTr === "string" && settings.lrn.learningStateLabelTr.length > 0)
            return settings.lrn.learningStateLabelTr
        if (stateKey === "manually_off") return "Öğrenme kapalı"
        if (stateKey === "manually_paused") return "Geçici olarak duraklatıldı"
        if (stateKey === "auto_paused") return "Otomatik duraklatıldı"
        return "Öğrenme etkin"
    }
    readonly property string pauseReason: (settings.lrn && typeof settings.lrn.learningPauseReasonTr === "string")
        ? settings.lrn.learningPauseReasonTr
        : ""
    readonly property bool autoEnabledVal: {
        if (typeof prefs.autoEnabled === "boolean") return prefs.autoEnabled
        if (settings.lrn && typeof settings.lrn.learningAutoEnabled === "boolean") return settings.lrn.learningAutoEnabled
        if (settings.lrn && settings.lrn.settings && typeof settings.lrn.settings.enabled === "boolean") return settings.lrn.settings.enabled
        return true
    }
    readonly property bool manualPausedVal: {
        if (typeof prefs.manualPaused === "boolean") return prefs.manualPaused
        if (settings.lrn && typeof settings.lrn.learningManualPaused === "boolean") return settings.lrn.learningManualPaused
        return stateKey === "manually_paused"
    }
    readonly property bool pauseInGamesVal: typeof prefs.pauseInGames === "boolean" ? prefs.pauseInGames : true
    readonly property bool pauseOnHighRamVal: typeof prefs.pauseOnHighRam === "boolean" ? prefs.pauseOnHighRam : true
    readonly property bool pauseOnHighCpuVal: typeof prefs.pauseOnHighCpu === "boolean" ? prefs.pauseOnHighCpu : true
    readonly property bool autoMergeVal: typeof prefs.autoMergeDuplicates === "boolean" ? prefs.autoMergeDuplicates : true
    readonly property bool autoEvalLowVal: typeof prefs.autoEvaluateLowSuccess === "boolean" ? prefs.autoEvaluateLowSuccess : true
    readonly property bool autoCleanUnusedVal: typeof prefs.autoCleanUnused === "boolean" ? prefs.autoCleanUnused : true
    readonly property bool autoPermDeleteVal: typeof prefs.autoPermanentDelete === "boolean" ? prefs.autoPermanentDelete : false
    readonly property int archiveDaysVal: Math.max(7, Math.min(90, Number(prefs.archiveRetentionDays !== undefined ? prefs.archiveRetentionDays : 30)))
    readonly property int unusedEvalDaysVal: Math.max(30, Math.min(365, Number(prefs.unusedEvalDays !== undefined ? prefs.unusedEvalDays : 90)))

    // Bağımsızlık ve güvenlik sınırı bilgilendirmesi
    SurfaceCard {
        objectName: "learningPerfPolicyCard"
        Layout.fillWidth: true
        implicitHeight: policyCol.implicitHeight + 24
        color: theme.surfaceAlt
        border.color: theme.accentBorder
        ColumnLayout {
            id: policyCol
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
            spacing: 4
            Text {
                objectName: "learningPerfPolicyNote"
                Layout.fillWidth: true
                text: "Öğrenmeyi kapatmak mevcut becerilerin kullanımını ve gerçek zamanlı Muhafız güvenliğini etkilemez."
                color: theme.text
                font.pixelSize: 13
                font.weight: Font.DemiBold
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
            }
            Text {
                Layout.fillWidth: true
                text: "Mevcut durum: " + learningPerfRoot.stateLabel + (learningPerfRoot.pauseReason.length > 0 ? (" · Neden: " + learningPerfRoot.pauseReason) : "")
                color: learningPerfRoot.stateKey === "active" ? theme.success : (learningPerfRoot.stateKey === "manually_off" ? theme.muted : theme.warning)
                font.pixelSize: 12
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
            }
            Text {
                objectName: "learningPerfResumeNote"
                Layout.fillWidth: true
                visible: learningPerfRoot.stateKey !== "active"
                text: learningPerfRoot.stateKey === "auto_paused"
                    ? "Yeniden başlama koşulu: Kullanılabilir bellek %28'in üzerine çıktığında, işlemci kullanımı %70'in altına indiğinde ve oyun sona erdiğinde otomatik devam eder."
                    : (learningPerfRoot.stateKey === "manually_paused"
                        ? "Yeniden başlama koşulu: Aşağıdaki «Manuel yeniden başlat» düğmesine bastığınızda devam eder."
                        : "Yeniden başlama koşulu: «Otomatik öğrenmeyi etkinleştir» anahtarını açtığınızda devam eder.")
                color: theme.muted
                font.pixelSize: 12
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
            }
        }
    }

    // Kart 1: Otomatik Öğrenme ve Geçici Duraklatma
    SurfaceCard {
        Layout.fillWidth: true
        implicitHeight: stateCardCol.implicitHeight + 34
        ColumnLayout {
            id: stateCardCol
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 17 }
            spacing: 12

            Text {
                text: "Otomatik Öğrenme Durumu"
                color: theme.text
                font.pixelSize: 15
                font.weight: Font.DemiBold
                textFormat: Text.PlainText
            }

            // 1. Otomatik öğrenme açık/kapalı
            UiSwitch {
                objectName: "perfAutoLearningSwitch"
                text: "Otomatik öğrenmeyi etkinleştir"
                checked: learningPerfRoot.autoEnabledVal
                onToggled: settings._setLearningAutoEnabled(checked)
            }

            Text {
                Layout.fillWidth: true
                text: "Doğrulanan görevlerden yeni yöntemler çıkarır ve bu cihazda yerel olarak saklar."
                color: theme.muted
                font.pixelSize: 12
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
            }

            // 2 & 3. Öğrenmeyi geçici duraklat / Manuel yeniden başlat
            Flow {
                Layout.fillWidth: true
                spacing: 8
                ActionButton {
                    objectName: "perfPauseLearningBtn"
                    compact: true
                    quiet: true
                    enabled: learningPerfRoot.autoEnabledVal && !learningPerfRoot.manualPausedVal
                    text: "Öğrenmeyi geçici duraklat"
                    onClicked: settings._pauseLearningManually("Kullanıcı tarafından geçici olarak duraklatıldı")
                }
                ActionButton {
                    objectName: "perfResumeLearningBtn"
                    compact: true
                    primary: learningPerfRoot.manualPausedVal || learningPerfRoot.stateKey === "auto_paused"
                    enabled: learningPerfRoot.autoEnabledVal && (learningPerfRoot.manualPausedVal || learningPerfRoot.stateKey === "auto_paused")
                    text: "Manuel yeniden başlat"
                    onClicked: settings._resumeLearningManually()
                }
            }
        }
    }

    // Kart 2: Sistem Kaynağı ve Performans Koruması
    SurfaceCard {
        Layout.fillWidth: true
        implicitHeight: perfGuardCol.implicitHeight + 34
        ColumnLayout {
            id: perfGuardCol
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 17 }
            spacing: 10

            Text {
                text: "Sistem Kaynağı ve Performans Koruması"
                color: theme.text
                font.pixelSize: 15
                font.weight: Font.DemiBold
                textFormat: Text.PlainText
            }

            // 4. Oyun sırasında duraklat
            UiSwitch {
                objectName: "perfPauseInGamesSwitch"
                text: "Oyun sırasında duraklat"
                checked: learningPerfRoot.pauseInGamesVal
                onToggled: settings._updateLearningPerfSetting("pauseInGames", checked)
            }
            Text {
                Layout.fillWidth: true
                Layout.leftMargin: 4
                text: "Oyun algılandığında duraklar; oyun ve kısa bekleme süresi bittiğinde otomatik devam eder."
                color: theme.muted
                font.pixelSize: 12
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
            }

            // 5. Yüksek RAM kullanımında duraklat (gerçek bellek baskısı ve eşikler)
            UiSwitch {
                objectName: "perfPauseHighRamSwitch"
                text: "Yüksek RAM kullanımında duraklat"
                checked: learningPerfRoot.pauseOnHighRamVal
                onToggled: settings._updateLearningPerfSetting("pauseOnHighRam", checked)
            }
            Text {
                objectName: "perfMemAvailableNote"
                Layout.fillWidth: true
                Layout.leftMargin: 4
                text: "Kullanılabilir bellek %20'nin altına indiğinde duraklar, %28'in üzerine çıktığında devam eder. Linux disk önbelleği bellek baskısı sayılmaz."
                color: theme.muted
                font.pixelSize: 12
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
            }

            // 6. Yüksek CPU kullanımında duraklat
            UiSwitch {
                objectName: "perfPauseHighCpuSwitch"
                text: "Yüksek CPU kullanımında duraklat"
                checked: learningPerfRoot.pauseOnHighCpuVal
                onToggled: settings._updateLearningPerfSetting("pauseOnHighCpu", checked)
            }
            Text {
                objectName: "perfCpuThresholdNote"
                Layout.fillWidth: true
                Layout.leftMargin: 4
                text: "İşlemci kullanımı %85'in üzerine çıktığında duraklar, %70'in altına indiğinde devam eder."
                color: theme.muted
                font.pixelSize: 12
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
            }
        }
    }

    // Kart 3: Otomatik Temizlik, Saklama Süreleri ve Bakım
    SurfaceCard {
        Layout.fillWidth: true
        implicitHeight: maintPerfCol.implicitHeight + 34
        ColumnLayout {
            id: maintPerfCol
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 17 }
            spacing: 10

            Text {
                text: "Otomatik Düzenleme, Temizlik ve Bakım"
                color: theme.text
                font.pixelSize: 15
                font.weight: Font.DemiBold
                textFormat: Text.PlainText
            }

            // 7. Gereksiz tekrarları otomatik birleştir
            UiSwitch {
                objectName: "perfAutoMergeDuplicatesSwitch"
                text: "Gereksiz tekrarları otomatik birleştir"
                checked: learningPerfRoot.autoMergeVal
                onToggled: settings._updateLearningPerfSetting("autoMergeDuplicates", checked)
            }

            // 8. Başarısız dersleri otomatik değerlendir
            UiSwitch {
                objectName: "perfAutoEvalLowSuccessSwitch"
                text: "Başarısız dersleri otomatik değerlendir"
                checked: learningPerfRoot.autoEvalLowVal
                onToggled: settings._updateLearningPerfSetting("autoEvaluateLowSuccess", checked)
            }

            // 9. Gereksiz kayıtları otomatik temizle
            UiSwitch {
                objectName: "perfAutoCleanUnusedSwitch"
                text: "Gereksiz kayıtları otomatik temizle (Arşiv'e taşır)"
                checked: learningPerfRoot.autoCleanUnusedVal
                onToggled: settings._updateLearningPerfSetting("autoCleanUnused", checked)
            }

            // 10. Otomatik kalıcı silme (varsayılan kapalı, zorunlu & sabitli uyarısı)
            UiSwitch {
                objectName: "perfAutoPermDeleteSwitch"
                text: "Otomatik kalıcı silme (varsayılan kapalı)"
                checked: learningPerfRoot.autoPermDeleteVal
                onToggled: settings._updateLearningPerfSetting("autoPermanentDelete", checked)
            }
            Text {
                objectName: "perfAutoPermDeleteWarning"
                Layout.fillWidth: true
                Layout.leftMargin: 4
                text: "Varsayılan olarak kapalıdır. Etkinleştirilse bile zorunlu temel kayıtları ve sabitli/korunan kayıtları asla etkilemez; silmeden önce yerel yedek saklar."
                color: learningPerfRoot.autoPermDeleteVal ? theme.warning : theme.muted
                font.pixelSize: 12
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
            }

            Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; Layout.topMargin: 2; Layout.bottomMargin: 2 }

            // 11. Arşiv saklama süresi (gün: 7–90, varsayılan 30)
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 4
                RowLayout {
                    Layout.fillWidth: true
                    Text {
                        Layout.fillWidth: true
                        text: "Arşiv saklama süresi (7–90 gün)"
                        color: theme.text
                        font.pixelSize: 13
                        font.weight: Font.Medium
                        wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
                    }
                    Text {
                        objectName: "perfArchiveRetentionValueText"
                        text: String(Math.round(archiveRetentionSlider.value)) + " gün"
                        color: theme.accent
                        font.pixelSize: 13
                        font.weight: Font.DemiBold
                        textFormat: Text.PlainText
                    }
                }
                UiSlider {
                    id: archiveRetentionSlider
                    objectName: "perfArchiveRetentionSlider"
                    Layout.fillWidth: true
                    from: 7
                    to: 90
                    stepSize: 1
                    value: learningPerfRoot.archiveDaysVal
                    onMoved: settings._updateLearningPerfSetting("archiveRetentionDays", Math.round(value))
                }
            }

            // 12. Kullanılmayan kayıtları değerlendirme süresi (gün: 30–365, varsayılan 90)
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 4
                RowLayout {
                    Layout.fillWidth: true
                    Text {
                        Layout.fillWidth: true
                        text: "Kullanılmayan kayıtları değerlendirme süresi (30–365 gün)"
                        color: theme.text
                        font.pixelSize: 13
                        font.weight: Font.Medium
                        wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
                    }
                    Text {
                        objectName: "perfUnusedEvalDaysValueText"
                        text: String(Math.round(unusedEvalDaysSlider.value)) + " gün"
                        color: theme.accent
                        font.pixelSize: 13
                        font.weight: Font.DemiBold
                        textFormat: Text.PlainText
                    }
                }
                UiSlider {
                    id: unusedEvalDaysSlider
                    objectName: "perfUnusedEvalDaysSlider"
                    Layout.fillWidth: true
                    from: 30
                    to: 365
                    stepSize: 5
                    value: learningPerfRoot.unusedEvalDaysVal
                    onMoved: settings._updateLearningPerfSetting("unusedEvalDays", Math.round(value))
                }
            }

            Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; Layout.topMargin: 2; Layout.bottomMargin: 2 }

            // 13 & 14. Bakımı şimdi çalıştır / Son bakımı geri al
            Flow {
                Layout.fillWidth: true
                spacing: 8
                ActionButton {
                    objectName: "perfRunMaintenanceNowBtn"
                    compact: true
                    primary: true
                    glyph: "refresh"
                    text: "Bakımı şimdi çalıştır"
                    onClicked: settings._runLearningMaintenanceNow()
                }
                ActionButton {
                    objectName: "perfUndoLastMaintenanceBtn"
                    compact: true
                    quiet: true
                    text: "Son bakımı geri al"
                    onClicked: settings._undoLastLearningMaintenance()
                }
            }

            StatusBadge {
                visible: Boolean(settings.lrn && settings.lrn.statusMessage && settings.lrn.statusMessage.length > 0)
                text: settings.lrn ? String(settings.lrn.statusMessage || "") : ""
                tone: settings.lrn ? String(settings.lrn.statusTone || "success") : "success"
            }
        }
    }
}

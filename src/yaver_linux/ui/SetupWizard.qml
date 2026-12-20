import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Modern obsidian/anthracite/cyan Turkish setup wizard with hardware detection,
// Mandatory/Recommended/Optional component tiers, safe user-space install + rollback,
// free vs paid AI & search guides, voice/mic/speaker/wake-word, Muhafız/Portal permissions,
// resumable state, and final-stage real operational verification.
UiDialog {
    id: wizard
    objectName: "setupWizard"
    title: "Yaver Linux Kurulum Sihirbazı"
    glyph: "bulb"
    preferredWidth: 860
    closePolicy: Popup.NoAutoClose
    anchors.centerIn: parent

    readonly property var wiz: typeof setupWizard !== "undefined" ? setupWizard : null
    readonly property var appBackend: typeof backend !== "undefined" ? backend : null
    readonly property var steps: ["Sistem", "Bileşenler", "Yapay Zekâ", "Ses", "Muhafız", "Doğrulama"]
    property int step: wiz ? wiz.currentStep : 0
    property string componentFilter: "all"
    property int selectedSearchKeyIdx: 0
    readonly property var searchKeyProviders: [
        { id: "serper-search", label: "Google (Serper) · serper.dev" },
        { id: "brave-search", label: "Brave Search · api.search.brave.com" },
        { id: "exa-search", label: "Exa · dashboard.exa.ai" },
        { id: "tavily-search", label: "Tavily · app.tavily.com" }
    ]

    readonly property var feedState: (appBackend && appBackend.automation && appBackend.automation.guardianFeedState) ? appBackend.automation.guardianFeedState : ({})
    readonly property var daemonStatus: (appBackend && appBackend.automation && appBackend.automation.guardianDaemonStatus) ? appBackend.automation.guardianDaemonStatus : ({})
    readonly property var allChecks: (wiz && wiz.checks) ? wiz.checks : []
    readonly property var verifyResult: (wiz && wiz.verificationResult) ? wiz.verificationResult : ({})
    readonly property var verifyItems: (wiz && wiz.verificationItems) ? wiz.verificationItems : []
    readonly property int readyChecksCount: {
        var n = 0
        for (var i = 0; i < allChecks.length; i++) if (allChecks[i].ok) n++
        return n
    }
    readonly property int missingRecommendedInstallableCount: {
        var n = 0
        for (var i = 0; i < allChecks.length; i++) {
            var c = allChecks[i]
            if (c.tier === "recommended" && !c.ok && c.installable && !c.requiresPolkit) n++
        }
        return n
    }

    function tierStats(tierKey) {
        var total = 0, ready = 0
        for (var i = 0; i < allChecks.length; i++) {
            if (allChecks[i].tier === tierKey) {
                total++
                if (allChecks[i].ok) ready++
            }
        }
        return ready + "/" + total
    }

    function filteredChecks(tierKey) {
        var out = []
        for (var i = 0; i < allChecks.length; i++) {
            if (allChecks[i].tier === tierKey) out.push(allChecks[i])
        }
        return out
    }

    function goToStep(idx) {
        var clamped = Math.max(0, Math.min(steps.length - 1, idx))
        step = clamped
        if (clamped === 3 && appBackend && appBackend.voice)
            appBackend.voice.refreshDevices()
        if (wiz) {
            wiz.setStep(clamped)
            if (clamped === steps.length - 1 && !wiz.verifyBusy && (!verifyItems || verifyItems.length === 0))
                wiz.runVerification()
        }
    }

    onOpened: {
        if (wiz) {
            wiz.refresh()
            step = wiz.currentStep
            if (step === steps.length - 1 && !wiz.verifyBusy && (!verifyItems || verifyItems.length === 0))
                wiz.runVerification()
        }
    }

    Connections {
        target: wizard.wiz
        function onChanged() {
            if (wizard.wiz && wizard.step !== wizard.wiz.currentStep)
                wizard.step = wizard.wiz.currentStep
        }
    }

    contentItem: ColumnLayout {
        spacing: 12

        // 1. Stepper header: real progress bar + crisp interactive step pills
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 8
            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Text {
                    objectName: "wizardStepCounter"
                    text: "Adım " + (wizard.step + 1) + " / " + wizard.steps.length + " · " + wizard.steps[wizard.step]
                    color: theme.text
                    font.pixelSize: 12
                    font.weight: Font.DemiBold
                }
                Rectangle {
                    visible: Boolean(wizard.wiz && wizard.wiz.resumed)
                    radius: 8
                    implicitHeight: 20
                    implicitWidth: resumeLbl.implicitWidth + 12
                    color: theme.selectedBg
                    border.color: theme.accentBorder
                    Text {
                        id: resumeLbl
                        anchors.centerIn: parent
                        text: "Kaldığı yerden devam"
                        color: theme.accentSoft
                        font.pixelSize: 10
                        font.weight: Font.Medium
                    }
                }
                Item { Layout.fillWidth: true }
                Text {
                    text: wizard.allChecks.length > 0 ? (wizard.readyChecksCount + "/" + wizard.allChecks.length + " bileşen hazır") : ""
                    color: theme.muted
                    font.pixelSize: 11
                }
            }
            UiProgress {
                Layout.fillWidth: true
                from: 0
                to: Math.max(1, wizard.steps.length - 1)
                value: wizard.step
            }
            RowLayout {
                Layout.fillWidth: true
                spacing: 6
                Repeater {
                    model: wizard.steps
                    delegate: Rectangle {
                        required property int index
                        required property string modelData
                        objectName: "wizardStepPill_" + index
                        readonly property bool active: index === wizard.step
                        readonly property bool done: index < wizard.step
                        Layout.fillWidth: true
                        height: 30
                        radius: 10
                        color: active ? theme.accent : (done ? theme.selectedBg : theme.background)
                        border.width: 1
                        border.color: active ? theme.accent : (done ? theme.accentBorder : theme.borderSubtle)
                        Text {
                            anchors.centerIn: parent
                            width: parent.width - 8
                            horizontalAlignment: Text.AlignHCenter
                            text: (index + 1) + ". " + modelData
                            color: active ? theme.accentTextOn : (done ? theme.accentSoft : theme.muted)
                            font.pixelSize: 11
                            font.weight: active ? Font.DemiBold : Font.Medium
                            elide: Text.ElideRight
                        }
                        MouseArea {
                            anchors.fill: parent
                            cursorShape: Qt.PointingHandCursor
                            enabled: !(wizard.wiz && wizard.wiz.installBusy)
                            onClicked: wizard.goToStep(index)
                        }
                    }
                }
            }
        }

        // 2. Live status / error / rollback banner (shown only when present)
        Rectangle {
            objectName: "wizardFeedbackBanner"
            readonly property string errMsg: wizard.wiz ? wizard.wiz.lastError : ""
            readonly property string noteMsg: wizard.wiz ? wizard.wiz.lastNotice : ""
            visible: errMsg.length > 0 || noteMsg.length > 0
            Layout.fillWidth: true
            implicitHeight: fbRow.implicitHeight + 14
            radius: 10
            color: errMsg.length > 0 ? theme.dangerBg : theme.selectedBg
            border.color: errMsg.length > 0 ? theme.dangerBorder : theme.accentBorder
            RowLayout {
                id: fbRow
                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 9 }
                spacing: 8
                LineIcon {
                    Layout.preferredWidth: 16; Layout.preferredHeight: 16
                    kind: parent.parent.errMsg.length > 0 ? "alert" : "info"
                    ink: parent.parent.errMsg.length > 0 ? theme.danger : theme.accent
                }
                Text {
                    objectName: "wizardFeedbackText"
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    textFormat: Text.PlainText
                    text: parent.parent.errMsg.length > 0 ? parent.parent.errMsg : parent.parent.noteMsg
                    color: parent.parent.errMsg.length > 0 ? theme.danger : theme.text
                    font.pixelSize: 12
                }
                ActionButton {
                    text: "Kapat"
                    compact: true
                    quiet: true
                    onClicked: if (wizard.wiz) wizard.wiz.clearNotices()
                }
            }
        }

        // 3. Main scrollable step viewport (responsive height; never overflows footer)
        SurfaceCard {
            Layout.fillWidth: true
            Layout.preferredHeight: Math.max(360, Math.min(500, (wizard.parent ? wizard.parent.height - 275 : 460)))
            clip: true
            radius: theme.radiusCard
            color: theme.surfaceAlt

            StackLayout {
                anchors { fill: parent; margins: 14 }
                currentIndex: wizard.step

                // =============================================================
                // STEP 0 — SİSTEM (Otomatik Sistem ve Donanım Tespiti)
                // =============================================================
                UiScrollView {
                    id: step0Scroll
                    clip: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: Math.max(240, step0Scroll.availableWidth - 6)
                        spacing: 12

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 10
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 2
                                Text {
                                    text: "Otomatik sistem ve donanım tespiti"
                                    color: theme.text; font.pixelSize: 16; font.weight: Font.DemiBold
                                }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                                    text: "Yaver donanımınızı ve KDE Plasma Wayland ortamınızı salt okunur olarak algıladı. Mevcut hesaplarınız, ayarlarınız ve kişisel verileriniz değiştirilmez."
                                    color: theme.textSecondary; font.pixelSize: 12
                                }
                            }
                            ActionButton {
                                objectName: "wizardRefreshHardware"
                                text: "Yeniden tara"
                                glyph: "refresh"
                                compact: true
                                quiet: true
                                onClicked: if (wizard.wiz) wizard.wiz.refresh()
                            }
                        }

                        GridLayout {
                            objectName: "wizardHardwareGrid"
                            Layout.fillWidth: true
                            columns: width >= 540 ? 2 : 1
                            columnSpacing: 10
                            rowSpacing: 8
                            Repeater {
                                model: wizard.wiz ? wizard.wiz.hardwareCards : []
                                delegate: Rectangle {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    implicitHeight: hwRow.implicitHeight + 16
                                    radius: 12
                                    color: theme.surface
                                    border.color: modelData.ok ? theme.borderSubtle : theme.warning
                                    RowLayout {
                                        id: hwRow
                                        anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 10 }
                                        spacing: 10
                                        Rectangle {
                                            Layout.preferredWidth: 32; Layout.preferredHeight: 32
                                            radius: 9
                                            color: theme.background
                                            border.color: modelData.ok ? theme.accentBorder : theme.warning
                                            LineIcon {
                                                anchors.centerIn: parent
                                                width: 16; height: 16
                                                kind: modelData.icon || "chip"
                                                ink: modelData.ok ? theme.accent : theme.warning
                                            }
                                        }
                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            spacing: 2
                                            RowLayout {
                                                Layout.fillWidth: true
                                                Text {
                                                    Layout.fillWidth: true
                                                    text: modelData.label
                                                    color: theme.muted
                                                    font.pixelSize: 11
                                                    elide: Text.ElideRight
                                                }
                                                Rectangle {
                                                    width: 7; height: 7; radius: 4
                                                    color: modelData.ok ? theme.success : theme.warning
                                                }
                                            }
                                            Text {
                                                Layout.fillWidth: true
                                                text: modelData.value
                                                textFormat: Text.PlainText
                                                color: theme.text
                                                font.pixelSize: 12
                                                font.weight: Font.DemiBold
                                                elide: Text.ElideRight
                                            }
                                            Text {
                                                Layout.fillWidth: true
                                                text: modelData.detail
                                                textFormat: Text.PlainText
                                                wrapMode: Text.WordWrap
                                                color: theme.textSecondary
                                                font.pixelSize: 11
                                            }
                                        }
                                    }
                                }
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: secNoteCol.implicitHeight + 18
                            radius: 12
                            color: theme.background
                            border.color: theme.borderSubtle
                            ColumnLayout {
                                id: secNoteCol
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 11 }
                                spacing: 4
                                Text {
                                    text: "Güvenlik ve veri koruma ilkeleri"
                                    color: theme.accentSoft; font.pixelSize: 12; font.weight: Font.DemiBold
                                }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                                    color: theme.textSecondary; font.pixelSize: 12; lineHeight: 1.45
                                    text: "• API anahtarları ve parolalar yalnız KWallet güvenli deposunda saklanır.\n"
                                        + "• Yaver yönetici (sudo) parolası istemez; sistem paketleri ve kök işlemleri gerektiğinde KDE Polkit penceresinde onayınıza sunulur.\n"
                                        + "• İstediğiniz adımda 'Sonra devam et' diyerek çıkabilir, bir sonraki açılışta kaldığınız adımdan devam edebilirsiniz."
                                }
                            }
                        }
                    }
                }

                // =============================================================
                // STEP 1 — BİLEŞENLER (Zorunlu / Önerilen / İsteğe Bağlı + Kurulum & Geri Alma)
                // =============================================================
                UiScrollView {
                    id: step1Scroll
                    clip: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: Math.max(240, step1Scroll.availableWidth - 6)
                        spacing: 10

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 2
                                Text {
                                    text: "Bileşenler ve güvenli kurulum"
                                    color: theme.text; font.pixelSize: 16; font.weight: Font.DemiBold
                                }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                                    text: "Kullanıcı alanı bileşenlerini terminale girmeden tek tıkla kurabilirsiniz. Hata veya iptalde atomik geri alma uygulanır; sistem paketleri (Polkit) otomatik başlatılmaz."
                                    color: theme.textSecondary; font.pixelSize: 12
                                }
                            }
                            ActionButton {
                                objectName: "wizardInstallRecommendedBtn"
                                text: wizard.missingRecommendedInstallableCount > 0
                                    ? ("Eksik önerilenleri kur (" + wizard.missingRecommendedInstallableCount + ")")
                                    : "Önerilenler hazır"
                                accentFill: wizard.missingRecommendedInstallableCount > 0
                                compact: true
                                enabled: wizard.missingRecommendedInstallableCount > 0 && !(wizard.wiz && wizard.wiz.installBusy)
                                onClicked: if (wizard.wiz) wizard.wiz.installRecommendedMissing()
                            }
                            ActionButton {
                                objectName: "wizardRefreshComponents"
                                text: "Yenile"
                                glyph: "refresh"
                                compact: true
                                quiet: true
                                enabled: !(wizard.wiz && wizard.wiz.installBusy)
                                onClicked: if (wizard.wiz) wizard.wiz.refresh()
                            }
                        }

                        // Tier filter tabs
                        Flow {
                            Layout.fillWidth: true
                            spacing: 6
                            Repeater {
                                model: [
                                    { key: "all", label: "Tümü (" + wizard.allChecks.length + ")" },
                                    { key: "required", label: "Zorunlu · " + wizard.tierStats("required") },
                                    { key: "recommended", label: "Önerilen · " + wizard.tierStats("recommended") },
                                    { key: "optional", label: "İsteğe bağlı · " + wizard.tierStats("optional") }
                                ]
                                delegate: ActionButton {
                                    required property var modelData
                                    objectName: "wizardTierFilter_" + modelData.key
                                    text: modelData.label
                                    compact: true
                                    quiet: wizard.componentFilter !== modelData.key
                                    primary: wizard.componentFilter === modelData.key
                                    onClicked: wizard.componentFilter = modelData.key
                                }
                            }
                        }

                        // Live install progress bar + cancel button
                        Rectangle {
                            objectName: "wizardInstallProgressCard"
                            visible: Boolean(wizard.wiz && wizard.wiz.installBusy)
                            Layout.fillWidth: true
                            implicitHeight: progCol.implicitHeight + 18
                            radius: 12
                            color: theme.selectedBg
                            border.color: theme.accent
                            ColumnLayout {
                                id: progCol
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 10 }
                                spacing: 6
                                RowLayout {
                                    Layout.fillWidth: true
                                    Text {
                                        Layout.fillWidth: true
                                        text: wizard.wiz ? wizard.wiz.installStage : ""
                                        textFormat: Text.PlainText
                                        color: theme.text; font.pixelSize: 12; font.weight: Font.Medium
                                        wrapMode: Text.WordWrap
                                    }
                                    Text {
                                        text: (wizard.wiz ? wizard.wiz.installProgress : 0) + "%"
                                        color: theme.accent; font.pixelSize: 12; font.weight: Font.DemiBold
                                    }
                                    ActionButton {
                                        objectName: "wizardCancelInstallBtn"
                                        text: "İptal ve geri al"
                                        compact: true
                                        quiet: true
                                        onClicked: if (wizard.wiz) wizard.wiz.cancelInstall()
                                    }
                                }
                                UiProgress {
                                    Layout.fillWidth: true
                                    from: 0; to: 100
                                    value: wizard.wiz ? wizard.wiz.installProgress : 0
                                }
                            }
                        }

                        // Grouped component tiers
                        Repeater {
                            model: [
                                { key: "required", title: "Zorunlu Bileşenler", subtitle: "Yaver'in güvenli ve eksiksiz çalışması için temel altyapı" },
                                { key: "recommended", title: "Önerilen Bileşenler", subtitle: "Sesli asistan, internet araştırması, Muhafız taraması ve KDE menü kaydı" },
                                { key: "optional", title: "İsteğe Bağlı Bileşenler", subtitle: "Uyandırma kelimesi, OCR, tarayıcı otomasyonu, Pocket TTS ve sistem paketleri" }
                            ]
                            delegate: ColumnLayout {
                                required property var modelData
                                readonly property var tierItems: wizard.filteredChecks(modelData.key)
                                visible: (wizard.componentFilter === "all" || wizard.componentFilter === modelData.key) && tierItems.length > 0
                                Layout.fillWidth: true
                                spacing: 6

                                RowLayout {
                                    Layout.fillWidth: true
                                    Layout.topMargin: 4
                                    Text {
                                        text: modelData.title
                                        color: modelData.key === "required" ? theme.accentSoft : theme.text
                                        font.pixelSize: 13; font.weight: Font.DemiBold
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        text: "· " + modelData.subtitle
                                        color: theme.muted; font.pixelSize: 11
                                        elide: Text.ElideRight
                                    }
                                }

                                Repeater {
                                    model: parent.tierItems
                                    delegate: Rectangle {
                                        required property var modelData
                                        objectName: "wizardComponentRow_" + modelData.id
                                        Layout.fillWidth: true
                                        implicitHeight: cRow.implicitHeight + 14
                                        radius: 10
                                        color: theme.surface
                                        border.color: modelData.ok ? theme.borderSubtle : (modelData.tier === "required" ? theme.warning : theme.border)
                                        RowLayout {
                                            id: cRow
                                            anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 9 }
                                            spacing: 10
                                            LineIcon {
                                                Layout.preferredWidth: 16; Layout.preferredHeight: 16
                                                kind: modelData.ok ? "check" : (modelData.tier === "optional" ? "info" : "alert")
                                                ink: modelData.ok ? theme.success : (modelData.tier === "optional" ? theme.muted : theme.warning)
                                            }
                                            ColumnLayout {
                                                Layout.fillWidth: true
                                                spacing: 2
                                                Flow {
                                                    Layout.fillWidth: true
                                                    spacing: 6
                                                    Text {
                                                        text: modelData.label
                                                        textFormat: Text.PlainText
                                                        color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold
                                                    }
                                                    Rectangle {
                                                        radius: 6
                                                        implicitHeight: 18
                                                        implicitWidth: costTxt.implicitWidth + 10
                                                        color: theme.background
                                                        border.color: (!modelData.ok && modelData.requiresPolkit) ? theme.warning : theme.borderSubtle
                                                        Text {
                                                            id: costTxt
                                                            anchors.centerIn: parent
                                                            text: (!modelData.ok && modelData.requiresPolkit) ? "Polkit gerekir" : (modelData.costLabel || "Ücretsiz")
                                                            color: (!modelData.ok && modelData.requiresPolkit) ? theme.warning : theme.accentSoft
                                                            font.pixelSize: 10
                                                        }
                                                    }
                                                    Text {
                                                        visible: Boolean(modelData.sizeHint)
                                                        text: modelData.sizeHint + (modelData.license ? (" · " + modelData.license) : "")
                                                        color: theme.subtle; font.pixelSize: 10
                                                        height: 18; verticalAlignment: Text.AlignVCenter
                                                    }
                                                }
                                                Text {
                                                    Layout.fillWidth: true
                                                    text: modelData.detail
                                                    textFormat: Text.PlainText
                                                    wrapMode: Text.WordWrap
                                                    color: theme.muted; font.pixelSize: 11
                                                }
                                                Text {
                                                    visible: Boolean(modelData.lastError && modelData.lastError.length > 0)
                                                    Layout.fillWidth: true
                                                    text: "Son hata: " + modelData.lastError
                                                    textFormat: Text.PlainText
                                                    wrapMode: Text.WordWrap
                                                    color: theme.danger; font.pixelSize: 11
                                                }
                                            }
                                            RowLayout {
                                                spacing: 6
                                                ActionButton {
                                                    objectName: "wizardInstall_" + modelData.id
                                                    visible: !modelData.ok && modelData.installable && !modelData.requiresPolkit
                                                    text: "Kur"
                                                    compact: true
                                                    primary: true
                                                    enabled: !(wizard.wiz && wizard.wiz.installBusy)
                                                    onClicked: if (wizard.wiz) wizard.wiz.installComponentById(modelData.id)
                                                }
                                                ActionButton {
                                                    objectName: "wizardRollback_" + modelData.id
                                                    visible: Boolean(modelData.rollbackAvailable)
                                                    text: "Geri al"
                                                    compact: true
                                                    quiet: true
                                                    enabled: !(wizard.wiz && wizard.wiz.installBusy)
                                                    onClicked: if (wizard.wiz) wizard.wiz.rollbackComponent(modelData.id)
                                                }
                                                ActionButton {
                                                    objectName: "wizardCopyCmd_" + modelData.id
                                                    visible: !modelData.ok && !modelData.installable && Boolean(modelData.manualCommand && modelData.manualCommand.length > 0)
                                                    text: "Komutu kopyala"
                                                    glyph: "copy"
                                                    compact: true
                                                    quiet: true
                                                    onClicked: if (wizard.wiz) wizard.wiz.copyCommand(modelData.manualCommand)
                                                }
                                                Text {
                                                    visible: modelData.ok && !modelData.rollbackAvailable
                                                    text: "Hazır"
                                                    color: theme.success; font.pixelSize: 11; font.weight: Font.DemiBold
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }

                        // Compact install & rollback audit trail
                        Rectangle {
                            objectName: "wizardHistoryCard"
                            visible: Boolean(wizard.wiz && wizard.wiz.installHistory && wizard.wiz.installHistory.length > 0)
                            Layout.fillWidth: true
                            implicitHeight: histCol.implicitHeight + 16
                            radius: 10
                            color: theme.background
                            border.color: theme.borderSubtle
                            ColumnLayout {
                                id: histCol
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 10 }
                                spacing: 4
                                Text { text: "Kurulum ve geri alma geçmişi"; color: theme.textSecondary; font.pixelSize: 11; font.weight: Font.DemiBold }
                                Repeater {
                                    model: wizard.wiz ? wizard.wiz.installHistory : []
                                    delegate: Text {
                                        required property var modelData
                                        Layout.fillWidth: true
                                        wrapMode: Text.WordWrap
                                        textFormat: Text.PlainText
                                        color: modelData.ok ? theme.muted : theme.warning
                                        font.pixelSize: 11
                                        text: "• [" + modelData.action + "] " + modelData.componentId + ": " + modelData.detail
                                    }
                                }
                            }
                        }
                    }
                }

                // =============================================================
                // STEP 2 — YAPAY ZEKÂ (Codex / Gemini, API Rehberi, Ücretsiz / Ücretli)
                // =============================================================
                UiScrollView {
                    id: step2Scroll
                    clip: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: Math.max(240, step2Scroll.availableWidth - 6)
                        spacing: 12

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 2
                            Text { text: "Yapay zekâ hesapları, API rehberi ve ücretsiz/ücretli seçenekler"; color: theme.text; font.pixelSize: 16; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                            Text {
                                Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                color: theme.textSecondary; font.pixelSize: 12
                                text: "Mevcut abonelik hesabınızla başlayabilir veya isteğe bağlı API anahtarı ekleyebilirsiniz. Durum: " + (wizard.appBackend ? wizard.appBackend.status : "Hazır")
                            }
                        }

                        // Quick account connect buttons (only triggered when explicitly clicked by user)
                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: acctCol.implicitHeight + 18
                            radius: 12
                            color: theme.surface
                            border.color: theme.border
                            ColumnLayout {
                                id: acctCol
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 11 }
                                spacing: 8
                                Text { text: "Abonelik ile hızlı bağlantı (tarayıcıda resmî oturum)"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold }
                                Flow {
                                    Layout.fillWidth: true
                                    spacing: 10
                                    ActionButton {
                                        objectName: "wizardConnectCodex"
                                        text: "ChatGPT (Codex) ile bağlan"
                                        accentFill: true
                                        glyph: "key"
                                        onClicked: if (wizard.appBackend) { wizard.appBackend.setChatProvider("codex"); wizard.appBackend.connectCodex() }
                                    }
                                    ActionButton {
                                        objectName: "wizardConnectAcp"
                                        text: "Google AI Pro ile bağlan"
                                        glyph: "key"
                                        onClicked: if (wizard.appBackend) { wizard.appBackend.setChatProvider("antigravity_acp"); wizard.appBackend.connectAntigravityAcp() }
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                                    color: theme.muted; font.pixelSize: 11
                                    text: "Giriş sağlayıcının kendi sayfasında yapılır; Yaver parolanızı görmez. Bilgisayar başında değilseniz bu adımı atlayıp Ayarlar → Hesaplar üzerinden daha sonra bağlanabilirsiniz."
                                }
                            }
                        }

                        // Free vs Paid guide cards
                        Repeater {
                            model: wizard.wiz ? wizard.wiz.providerGuides : []
                            delegate: Rectangle {
                                required property var modelData
                                objectName: "wizardProviderGuide_" + modelData.id
                                Layout.fillWidth: true
                                implicitHeight: gCol.implicitHeight + 16
                                radius: 12
                                color: theme.surface
                                border.color: theme.borderSubtle
                                ColumnLayout {
                                    id: gCol
                                    anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 10 }
                                    spacing: 6
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        Text {
                                            Layout.fillWidth: true
                                            text: modelData.title
                                            color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                                            wrapMode: Text.WordWrap
                                        }
                                        Rectangle {
                                            radius: 8
                                            implicitHeight: 20
                                            implicitWidth: badgeL.implicitWidth + 12
                                            color: theme.background
                                            border.color: modelData.costTone === "warning" ? theme.warning : (modelData.costTone === "success" ? theme.success : theme.accentBorder)
                                            Text {
                                                id: badgeL
                                                anchors.centerIn: parent
                                                text: modelData.costBadge
                                                color: modelData.costTone === "warning" ? theme.warning : (modelData.costTone === "success" ? theme.success : theme.accentSoft)
                                                font.pixelSize: 10; font.weight: Font.Medium
                                            }
                                        }
                                    }
                                    Text {
                                        Layout.fillWidth: true; wrapMode: Text.WordWrap
                                        text: modelData.summary
                                        color: theme.textSecondary; font.pixelSize: 12
                                    }
                                    Repeater {
                                        model: modelData.steps || []
                                        delegate: Text {
                                            required property int index
                                            required property string modelData
                                            Layout.fillWidth: true; wrapMode: Text.WordWrap
                                            text: (index + 1) + ". " + modelData
                                            color: theme.muted; font.pixelSize: 11
                                        }
                                    }
                                    RowLayout {
                                        Layout.fillWidth: true
                                        Item { Layout.fillWidth: true }
                                        ActionButton {
                                            visible: Boolean(modelData.url)
                                            text: "Resmî rehber / sayfa ↗"
                                            compact: true
                                            quiet: true
                                            onClicked: if (wizard.appBackend) wizard.appBackend.openSource(modelData.url)
                                        }
                                    }
                                }
                            }
                        }

                        // Direct safe KWallet API key storage (OpenAI + Search providers)
                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: keyCol.implicitHeight + 18
                            radius: 12
                            color: theme.background
                            border.color: theme.border
                            ColumnLayout {
                                id: keyCol
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 11 }
                                spacing: 8
                                Text { text: "İsteğe bağlı API anahtarı ekle (yalnız KWallet)"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                                    color: theme.muted; font.pixelSize: 11
                                    text: "OpenAI API (ücretli · bütçe sınırı " + (wizard.appBackend ? wizard.appBackend.openaiBudgetDisplay : "") + ") veya isteğe bağlı internet arama anahtarlarını güvenle kaydedebilirsiniz."
                                }
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 8
                                    SettingInput {
                                        id: wizardOpenAiKey
                                        objectName: "wizardOpenAiKeyInput"
                                        Layout.fillWidth: true
                                        echoMode: TextInput.Password
                                        maximumLength: 512
                                        placeholderText: (wizard.appBackend && wizard.appBackend.integrations && wizard.appBackend.integrations.openaiApiConfigured)
                                            ? "OpenAI API anahtarı KWallet'ta kayıtlı (değiştirmek için yenisini girin)"
                                            : "OpenAI API anahtarı (sk-...) — isteğe bağlı, ücretli"
                                    }
                                    ActionButton {
                                        objectName: "wizardSaveOpenAiKeyBtn"
                                        compact: true
                                        text: "KWallet'a kaydet"
                                        enabled: Boolean(wizard.appBackend && wizard.appBackend.integrations && !wizard.appBackend.integrations.busy && wizardOpenAiKey.text.trim().length >= 8)
                                        onClicked: {
                                            wizard.appBackend.integrations.saveKey("openai-api", wizardOpenAiKey.text.trim())
                                            wizardOpenAiKey.text = ""
                                        }
                                    }
                                }
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 8
                                    UiCombo { label: "Arama sağlayıcısı"
                                        id: wizardSearchProviderCombo
                                        objectName: "wizardSearchProviderCombo"
                                        Layout.preferredWidth: 220
                                        model: wizard.searchKeyProviders
                                        textRole: "label"
                                        currentIndex: wizard.selectedSearchKeyIdx
                                        onActivated: wizard.selectedSearchKeyIdx = currentIndex
                                    }
                                    SettingInput {
                                        id: wizardSearchKeyInput
                                        objectName: "wizardSearchKeyInput"
                                        Layout.fillWidth: true
                                        echoMode: TextInput.Password
                                        maximumLength: 512
                                        placeholderText: "Arama API anahtarı (isteğe bağlı)"
                                    }
                                    ActionButton {
                                        objectName: "wizardSaveSearchKeyBtn"
                                        compact: true
                                        text: "Kaydet"
                                        enabled: Boolean(wizard.appBackend && wizard.appBackend.integrations && !wizard.appBackend.integrations.busy && wizardSearchKeyInput.text.trim().length >= 8)
                                        onClicked: {
                                            var svc = wizard.searchKeyProviders[wizard.selectedSearchKeyIdx].id
                                            wizard.appBackend.integrations.saveKey(svc, wizardSearchKeyInput.text.trim())
                                            wizardSearchKeyInput.text = ""
                                        }
                                    }
                                }
                                Text {
                                    visible: Boolean(wizard.appBackend && wizard.appBackend.integrations && wizard.appBackend.integrations.status.length > 0)
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    color: theme.accentSoft; font.pixelSize: 11
                                    text: (wizard.appBackend && wizard.appBackend.integrations) ? wizard.appBackend.integrations.status : ""
                                }
                            }
                        }
                    }
                }

                // =============================================================
                // STEP 3 — SES (Ses Motoru, Mikrofon, Hoparlör, Uyandırma Kelimesi)
                // =============================================================
                UiScrollView {
                    id: step3Scroll
                    clip: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: Math.max(240, step3Scroll.availableWidth - 6)
                        spacing: 12

                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 2
                            Text { text: "Ses motoru, mikrofon, hoparlör ve uyandırma kelimesi"; color: theme.text; font.pixelSize: 16; font.weight: Font.DemiBold }
                            Text {
                                Layout.fillWidth: true; wrapMode: Text.WordWrap
                                text: "Varsayılan konuşma tanıma ve Türkçe ses sentezi tamamen ücretsiz ve cihaz içindedir. Sihirbaz mikrofonu otomatik açmaz."
                                color: theme.textSecondary; font.pixelSize: 12
                            }
                        }

                        UiSwitch {
                            objectName: "wizardVoiceEnabledSwitch"
                            text: "Sesli asistanı etkinleştir"
                            checked: Boolean(wizard.appBackend && wizard.appBackend.voice && wizard.appBackend.voice.enabled)
                            onToggled: if (wizard.appBackend && wizard.appBackend.voice) wizard.appBackend.voice.setEnabled(checked)
                        }

                        // TTS & STT engine card
                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: engineCol.implicitHeight + 18
                            radius: 12
                            color: theme.surface
                            border.color: theme.borderSubtle
                            ColumnLayout {
                                id: engineCol
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 11 }
                                spacing: 8
                                Text { text: "Konuşma sentezi (TTS · Ücretsiz, çevrimdışı)"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold }
                                UiCombo { label: "Konuşma motoru"
                                    objectName: "wizardTtsEngine"
                                    Layout.fillWidth: true
                                    model: [
                                        (!wizard.wiz || wizard.wiz.pocketAvailable) ? "Pocket TTS · Doğal Türkçe ses (Ücretsiz · Yerel)" : "Pocket TTS · Kurulu değil (Piper kullanılır)",
                                        "Piper · Hafif yerel Türkçe ses (Ücretsiz · Çevrimdışı)"
                                    ]
                                    currentIndex: (wizard.appBackend && wizard.appBackend.voice && wizard.appBackend.voice.ttsEngine === "piper") ? 1 : 0
                                    onActivated: if (wizard.appBackend && wizard.appBackend.voice) wizard.appBackend.voice.selectEngine(currentIndex === 0 ? "pocket" : "piper", wizard.appBackend.voice.pocketVoice)
                                }
                                UiCombo { label: "Ses"
                                    objectName: "wizardPocketVoiceCombo"
                                    Layout.fillWidth: true
                                    visible: Boolean(wizard.appBackend && wizard.appBackend.voice && wizard.appBackend.voice.ttsEngine === "pocket" && wizard.wiz && wizard.wiz.pocketAvailable)
                                    model: ["male_1", "male_2", "male_3", "female_1", "female_2", "female_3"]
                                    currentIndex: wizard.appBackend && wizard.appBackend.voice ? Math.max(0, model.indexOf(wizard.appBackend.voice.pocketVoice)) : 0
                                    onActivated: if (wizard.appBackend && wizard.appBackend.voice) wizard.appBackend.voice.selectEngine("pocket", currentText)
                                }
                                Text { text: "Konuşma tanıma motoru (STT)"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; Layout.topMargin: 4 }
                                UiCombo { label: "Konuşma tanıma motoru"
                                    objectName: "wizardSttEngineCombo"
                                    Layout.fillWidth: true
                                    model: [
                                        "Yerel Whisper · Ücretsiz, ses cihazdan çıkmaz (Önerilen)",
                                        "Otomatik · Önce yerel, ücretli bulut için her kayıtta açık onay",
                                        "OpenAI STT API · Ücretli, her kayıtta onay gerektirir"
                                    ]
                                    currentIndex: {
                                        var e = (wizard.appBackend && wizard.appBackend.voice) ? wizard.appBackend.voice.sttEngine : "local"
                                        return e === "auto" ? 1 : (e === "openai" ? 2 : 0)
                                    }
                                    onActivated: if (wizard.appBackend && wizard.appBackend.voice) wizard.appBackend.voice.selectSttEngine(["local", "auto", "openai"][currentIndex])
                                }
                            }
                        }

                        // Microphone & Speaker selection (read-only list; NO auto-capture)
                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: devCol.implicitHeight + 18
                            radius: 12
                            color: theme.surface
                            border.color: theme.borderSubtle
                            ColumnLayout {
                                id: devCol
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 11 }
                                spacing: 8
                                RowLayout {
                                    Layout.fillWidth: true
                                    Text { Layout.fillWidth: true; text: "Mikrofon ve hoparlör cihazları"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold }
                                    ActionButton {
                                        objectName: "wizardRefreshAudioDevices"
                                        text: "Cihazları yenile"
                                        glyph: "refresh"
                                        compact: true
                                        quiet: true
                                        onClicked: if (wizard.appBackend && wizard.appBackend.voice) wizard.appBackend.voice.refreshDevices()
                                    }
                                }
                                GridLayout {
                                    Layout.fillWidth: true
                                    columns: width >= 480 ? 2 : 1
                                    columnSpacing: 10
                                    rowSpacing: 8
                                    ColumnLayout {
                                        Layout.fillWidth: true; spacing: 4
                                        Text { text: "Giriş mikrofonu"; color: theme.muted; font.pixelSize: 11 }
                                        UiCombo { label: "Giriş mikrofonu"
                                            objectName: "wizardInputDeviceCombo"
                                            Layout.fillWidth: true
                                            model: (wizard.appBackend && wizard.appBackend.voice) ? wizard.appBackend.voice.inputs : []
                                            textRole: "name"; valueRole: "id"
                                            currentIndex: (wizard.appBackend && wizard.appBackend.voice) ? indexOfValue(wizard.appBackend.voice.inputDevice) : -1
                                            onActivated: if (wizard.appBackend && wizard.appBackend.voice) wizard.appBackend.voice.selectInputDevice(currentValue || "")
                                        }
                                    }
                                    ColumnLayout {
                                        Layout.fillWidth: true; spacing: 4
                                        Text { text: "Çıkış hoparlörü / kulaklık"; color: theme.muted; font.pixelSize: 11 }
                                        UiCombo { label: "Çıkış hoparlörü"
                                            objectName: "wizardOutputDeviceCombo"
                                            Layout.fillWidth: true
                                            model: (wizard.appBackend && wizard.appBackend.voice) ? wizard.appBackend.voice.outputs : []
                                            textRole: "name"; valueRole: "id"
                                            currentIndex: (wizard.appBackend && wizard.appBackend.voice) ? indexOfValue(wizard.appBackend.voice.outputDevice) : -1
                                            onActivated: if (wizard.appBackend && wizard.appBackend.voice) wizard.appBackend.voice.selectOutputDevice(currentValue || "")
                                        }
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    color: theme.muted; font.pixelSize: 11
                                    text: (wizard.appBackend && wizard.appBackend.voice && wizard.appBackend.voice.microphoneStatus)
                                        ? wizard.appBackend.voice.microphoneStatus
                                        : "Cihaz listesi salt okunur okunur; ses kaydı veya hoparlör testi yalnızca siz başlattığınızda yapılır."
                                }
                                Flow {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    ActionButton {
                                        objectName: "wizardPreviewVoiceBtn"
                                        text: "Hoparlör ses önizlemesi"
                                        compact: true
                                        enabled: Boolean(wizard.appBackend && wizard.appBackend.voice && wizard.appBackend.voice.canPreview && !wizard.appBackend.voice.active)
                                        onClicked: if (wizard.appBackend && wizard.appBackend.voice) wizard.appBackend.voice.preview()
                                    }
                                    ActionButton {
                                        objectName: "wizardStopPreviewBtn"
                                        text: "Sesi durdur"
                                        compact: true
                                        quiet: true
                                        visible: Boolean(wizard.appBackend && wizard.appBackend.voice && (wizard.appBackend.voice.state === "speaking" || wizard.appBackend.voice.state === "synthesizing"))
                                        onClicked: if (wizard.appBackend && wizard.appBackend.voice) wizard.appBackend.voice.stopAllSpeech()
                                    }
                                    ActionButton {
                                        objectName: "wizardTestMicBtn"
                                        text: (wizard.appBackend && wizard.appBackend.voice && wizard.appBackend.voice.active) ? "Mikrofon testini durdur" : "Mikrofonu test et"
                                        glyph: "mic"
                                        compact: true
                                        quiet: !(wizard.appBackend && wizard.appBackend.voice && wizard.appBackend.voice.active)
                                        enabled: Boolean(wizard.appBackend && wizard.appBackend.voice && (wizard.appBackend.voice.canRecord || wizard.appBackend.voice.active))
                                        onClicked: if (wizard.appBackend && wizard.appBackend.voice) {
                                            if (wizard.appBackend.voice.active) wizard.appBackend.endVoiceConversation()
                                            else wizard.appBackend.voice.start(true)
                                        }
                                    }
                                }
                                UiProgress {
                                    objectName: "wizardMicLevelBar"
                                    visible: Boolean(wizard.appBackend && wizard.appBackend.voice && wizard.appBackend.voice.active)
                                    Layout.fillWidth: true
                                    from: 0; to: 1
                                    value: (wizard.appBackend && wizard.appBackend.voice) ? wizard.appBackend.voice.inputLevel : 0
                                }
                                Text {
                                    objectName: "wizardVoiceLiveStatus"
                                    visible: text.length > 0
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    color: (wizard.appBackend && wizard.appBackend.voice && wizard.appBackend.voice.state === "error") ? theme.danger : theme.accentSoft
                                    font.pixelSize: 11
                                    text: (wizard.appBackend && wizard.appBackend.voice)
                                        ? (wizard.appBackend.voice.transcript && wizard.appBackend.voice.transcript.length > 0
                                            ? ("Algılanan konuşma: " + wizard.appBackend.voice.transcript)
                                            : (wizard.appBackend.voice.status || ""))
                                        : ""
                                }
                            }
                        }

                        // Wake word settings
                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: wakeCol.implicitHeight + 18
                            radius: 12
                            color: theme.surface
                            border.color: theme.borderSubtle
                            ColumnLayout {
                                id: wakeCol
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 11 }
                                spacing: 8
                                UiSwitch {
                                    objectName: "wizardWakeWordSwitch"
                                    text: "Uyandırma kelimesi ('Yaver uyan') · Çevrimdışı, isteğe bağlı"
                                    enabled: Boolean(wizard.appBackend && wizard.appBackend.voice && wizard.appBackend.voice.enabled)
                                    checked: Boolean(wizard.appBackend && wizard.appBackend.voice && wizard.appBackend.voice.wakeWordEnabled)
                                    onToggled: if (wizard.appBackend && wizard.appBackend.voice) wizard.appBackend.voice.setWakeWordEnabled(checked)
                                }
                                RowLayout {
                                    visible: Boolean(wizard.appBackend && wizard.appBackend.voice && wizard.appBackend.voice.wakeWordEnabled)
                                    Layout.fillWidth: true
                                    spacing: 10
                                    Text {
                                        text: "Hassasiyet · " + ((wizard.appBackend && wizard.appBackend.voice) ? wizard.appBackend.voice.wakeWordSensitivity.toFixed(2) : "0.50")
                                        color: theme.textSecondary; font.pixelSize: 12
                                    }
                                    UiSlider {
                                        objectName: "wizardWakeWordSlider"
                                        Layout.fillWidth: true
                                        from: 0.25; to: 0.85; stepSize: 0.05
                                        value: (wizard.appBackend && wizard.appBackend.voice) ? wizard.appBackend.voice.wakeWordSensitivity : 0.50
                                        onMoved: if (wizard.appBackend && wizard.appBackend.voice) wizard.appBackend.voice.configureWakeWord(value, wizard.appBackend.voice.wakeWordChime)
                                    }
                                    UiCheck {
                                        text: "Uyandırma sesi"
                                        checked: Boolean(wizard.appBackend && wizard.appBackend.voice && wizard.appBackend.voice.wakeWordChime)
                                        onToggled: if (wizard.appBackend && wizard.appBackend.voice) wizard.appBackend.voice.configureWakeWord(wizard.appBackend.voice.wakeWordSensitivity, checked)
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    color: theme.muted; font.pixelSize: 11
                                    text: (wizard.appBackend && wizard.appBackend.voice && wizard.appBackend.voice.wakeWordStatus)
                                        ? wizard.appBackend.voice.wakeWordStatus
                                        : "Varsayılan olarak kapalıdır; açtığınızda tüm dinleme yalnızca cihaz içinde gerçekleşir."
                                }
                            }
                        }
                    }
                }

                // =============================================================
                // STEP 4 — GUARDIAN (Muhafız Tercihleri & Bilgisayar Kontrolü İzinleri)
                // =============================================================
                UiScrollView {
                    id: step4Scroll
                    clip: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: Math.max(240, step4Scroll.availableWidth - 6)
                        spacing: 12

                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 2
                            Text { text: "Muhafız koruması ve bilgisayar kontrolü izinleri"; color: theme.text; font.pixelSize: 16; font.weight: Font.DemiBold }
                            Text {
                                Layout.fillWidth: true; wrapMode: Text.WordWrap
                                text: "Güvenlik düzeyini ve masaüstü kontrol sınırlarını belirleyin. Polkit veya KDE Uzaktan Denetim izni burada otomatik istenmez."
                                color: theme.textSecondary; font.pixelSize: 12
                            }
                        }

                        // Working mode explanation
                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: modeCol.implicitHeight + 18
                            radius: 12
                            color: theme.surface
                            border.color: theme.borderSubtle
                            ColumnLayout {
                                id: modeCol
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 11 }
                                spacing: 8
                                RowLayout {
                                    Layout.fillWidth: true
                                    Text { Layout.fillWidth: true; text: "Çalışma modu"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold }
                                    Text {
                                        objectName: "wizardActiveModeBadge"
                                        text: "Aktif: " + (wizard.appBackend ? wizard.appBackend.mode : "Sadece Öneri")
                                        color: theme.accentSoft; font.pixelSize: 11; font.weight: Font.DemiBold
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                                    color: theme.textSecondary; font.pixelSize: 12; lineHeight: 1.4
                                    text: "• Sadece Öneri (önerilen başlangıç): Tamamen salt okunurdur, hiçbir sistem veya dosya değişikliği yapmaz.\n"
                                        + "• Tam Yetki modu: Kalıcı sudo değildir; paket, dosya silme, servis ve kritik işlemler her zaman açık onay + Polkit gerektirir. Üst çubuktan veya aşağıdan geçebilirsiniz."
                                }
                                Flow {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    ActionButton {
                                        objectName: "wizardModeAdviceBtn"
                                        text: "Sadece Öneri"
                                        compact: true
                                        primary: !wizard.appBackend || wizard.appBackend.mode !== "Root"
                                        quiet: Boolean(wizard.appBackend && wizard.appBackend.mode === "Root")
                                        onClicked: if (wizard.appBackend) wizard.appBackend.setMode("Sadece Öneri")
                                    }
                                    ActionButton {
                                        objectName: "wizardModeRootBtn"
                                        text: "Tam Yetki moduna geç"
                                        glyph: "shield"
                                        compact: true
                                        consent: true
                                        tone: "root"
                                        primary: Boolean(wizard.appBackend && wizard.appBackend.mode === "Root")
                                        quiet: !wizard.appBackend || wizard.appBackend.mode !== "Root"
                                        onClicked: if (wizard.appBackend) wizard.appBackend.setMode("Root")
                                    }
                                }
                            }
                        }

                        // Muhafız preferences card
                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: guardCol.implicitHeight + 18
                            radius: 12
                            color: theme.surface
                            border.color: theme.borderSubtle
                            ColumnLayout {
                                id: guardCol
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 11 }
                                spacing: 8
                                Text { text: "Muhafız güvenlik tercihleri"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold }
                                UiSwitch {
                                    objectName: "wizardMuhafızEnabledSwitch"
                                    text: "Düzenli sistem sağlığı izlemesi (5 dakikada bir, düşük kaynaklı)"
                                    checked: Boolean(wizard.appBackend && wizard.appBackend.automation && wizard.appBackend.automation.guardianEnabled)
                                    onToggled: if (wizard.appBackend && wizard.appBackend.automation) wizard.appBackend.automation.setGuardianEnabled(checked)
                                }
                                UiSwitch {
                                    objectName: "wizardMuhafızRealtimeSwitch"
                                    text: "Gerçek zamanlı temel koruma (parola kasası, bütünlük ve ağ)"
                                    checked: Boolean(wizard.appBackend && wizard.appBackend.automation && wizard.appBackend.automation.guardianRealtimeEnabled)
                                    enabled: Boolean(wizard.appBackend && wizard.appBackend.automation && wizard.appBackend.automation.guardianEnabled)
                                    onToggled: if (wizard.appBackend && wizard.appBackend.automation) wizard.appBackend.automation.setGuardianRealtimeEnabled(checked)
                                }
                                UiSwitch {
                                    objectName: "wizardMuhafızAvRealtimeSwitch"
                                    text: "Anlık antivirüs dosya ve indirme taraması (yeni kurulumda isteğe bağlı)"
                                    checked: Boolean(wizard.appBackend && wizard.appBackend.automation && wizard.appBackend.automation.guardianAntivirusRealtimeEnabled)
                                    enabled: Boolean(wizard.appBackend && wizard.appBackend.automation && wizard.appBackend.automation.guardianEnabled && wizard.appBackend.automation.guardianRealtimeEnabled)
                                    onToggled: if (wizard.appBackend && wizard.appBackend.automation) wizard.appBackend.automation.setGuardianAntivirusRealtimeEnabled(checked)
                                }
                                UiSwitch {
                                    objectName: "wizardDaemonSwitch"
                                    text: "Yaver kapalıyken de koru (kullanıcı systemd hizmeti · Polkit gerekmez)"
                                    checked: Boolean(wizard.daemonStatus.active && wizard.daemonStatus.enabled)
                                    onToggled: if (wizard.appBackend && wizard.appBackend.automation) wizard.appBackend.automation.setGuardianContinuousDaemon(checked)
                                }
                                Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                                    color: theme.textSecondary; font.pixelSize: 12
                                    text: wizard.feedState.abuse_ch_key_configured
                                        ? "Ücretsiz abuse.ch Auth-Key KWallet'ta kayıtlı (ThreatFox, MalwareBazaar, URLhaus)."
                                        : "İsteğe bağlı ücretsiz tehdit akışı: auth.abuse.ch üzerinden ücretsiz Auth-Key alıp KWallet'a ekleyebilirsiniz."
                                }
                                RowLayout {
                                    Layout.fillWidth: true
                                    visible: !wizard.feedState.abuse_ch_key_configured
                                    spacing: 8
                                    SettingInput {
                                        id: wizardAbuseKey
                                        objectName: "wizardAbuseKeyInput"
                                        Layout.fillWidth: true
                                        echoMode: TextInput.Password
                                        placeholderText: "abuse.ch ücretsiz Auth-Key"
                                    }
                                    ActionButton {
                                        compact: true
                                        text: "KWallet'a kaydet"
                                        enabled: Boolean(wizard.appBackend && wizard.appBackend.automation && wizardAbuseKey.text.trim().length >= 8)
                                        onClicked: { wizard.appBackend.automation.saveAbuseChApiKey(wizardAbuseKey.text.trim()); wizardAbuseKey.text = "" }
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                                    color: theme.muted; font.pixelSize: 11
                                    text: "Not: Çekirdek erişim izleyici ve kök yardımcıları isteğe bağlıdır ve Polkit onayı gerektirir; bilgisayar başındayken Ayarlar → Gizlilik ve Güvenlik üzerinden kurulabilir."
                                }
                            }
                        }

                        // Computer control & privacy permissions card
                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: permCol.implicitHeight + 18
                            radius: 12
                            color: theme.surface
                            border.color: theme.borderSubtle
                            ColumnLayout {
                                id: permCol
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 11 }
                                spacing: 8
                                Text { text: "Bilgisayar kontrolü ve gizlilik izinleri"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold }
                                UiSwitch {
                                    objectName: "wizardScreenSharingSwitch"
                                    text: "KDE KDE ekran izniyle ekran paylaşımını kullanmaya izin ver"
                                    checked: Boolean(wizard.appBackend && wizard.appBackend.screenSharingAllowed)
                                    onToggled: if (wizard.appBackend) wizard.appBackend.setScreenSharingAllowed(checked)
                                }
                                UiSwitch {
                                    objectName: "wizardShareMetricsSwitch"
                                    text: "Sistem ölçümlerinin sayısal özetini modele gönder"
                                    checked: Boolean(wizard.appBackend && wizard.appBackend.shareMetrics)
                                    onToggled: if (wizard.appBackend) wizard.appBackend.setShareMetrics(checked)
                                }
                                UiSwitch {
                                    objectName: "wizardNotificationsSwitch"
                                    text: "Uzun görevler bitince yerel masaüstü bildirimi göster"
                                    checked: Boolean(wizard.appBackend && wizard.appBackend.desktopNotifications)
                                    onToggled: if (wizard.appBackend) wizard.appBackend.setDesktopNotifications(checked)
                                }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                                    color: theme.muted; font.pixelSize: 11; lineHeight: 1.4
                                    text: "Fiziksel fare/klavye denetimi yalnızca Tam Yetki modunda ve KDE 'Uzaktan Denetim' penceresinde vereceğiniz fiziksel onayla açılır. /dev/uinput atlatması kapalıdır; parola ve Polkit pencerelerinde girdi otomatik engellenir."
                                }
                                Text {
                                    objectName: "wizardPortalStatusText"
                                    visible: text.length > 0
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    color: (wizard.appBackend && wizard.appBackend.agent && wizard.appBackend.agent.portalInputActive) ? theme.success : theme.accentSoft
                                    font.pixelSize: 11
                                    text: (wizard.appBackend && wizard.appBackend.agent) ? wizard.appBackend.agent.portalInputStatus : ""
                                }
                                Flow {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    ActionButton {
                                        objectName: "wizardRequestPortalBtn"
                                        text: (wizard.appBackend && wizard.appBackend.agent && wizard.appBackend.agent.portalInputPending) ? "KDE Portal onayı bekleniyor…" : "KDE Portal kontrol izni iste"
                                        glyph: "screen"
                                        compact: true
                                        consent: true
                                        tone: "root"
                                        enabled: Boolean(wizard.appBackend && wizard.appBackend.mode === "Root" && wizard.appBackend.agent && !wizard.appBackend.agent.portalInputActive && !wizard.appBackend.agent.portalInputPending)
                                        onClicked: if (wizard.appBackend && wizard.appBackend.agent) wizard.appBackend.agent.requestPortalInput()
                                    }
                                    ActionButton {
                                        objectName: "wizardStopPortalBtn"
                                        text: "Portal kontrolünü durdur"
                                        compact: true
                                        quiet: true
                                        enabled: Boolean(wizard.appBackend && wizard.appBackend.agent && (wizard.appBackend.agent.portalInputActive || wizard.appBackend.agent.portalInputPending))
                                        onClicked: if (wizard.appBackend && wizard.appBackend.agent) wizard.appBackend.agent.stopPortalInput()
                                    }
                                }
                            }
                        }
                    }
                }

                // =============================================================
                // STEP 5 — DOĞRULAMA (Son Aşama Gerçek Çalışma Doğrulaması)
                // =============================================================
                UiScrollView {
                    id: step5Scroll
                    clip: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: Math.max(240, step5Scroll.availableWidth - 6)
                        spacing: 10

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 10
                            ColumnLayout {
                                Layout.fillWidth: true; spacing: 2
                                Text { text: "Gerçek çalışma doğrulaması"; color: theme.text; font.pixelSize: 16; font.weight: Font.DemiBold }
                                Text {
                                    objectName: "wizardVerifySummaryText"
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    color: theme.textSecondary; font.pixelSize: 12
                                    text: (wizard.wiz && wizard.wiz.verifyBusy)
                                        ? "Gerçek sistem, SQLite, yalıtım, Muhafız ve ses denetimleri çalışıyor…"
                                        : (wizard.verifyResult.summary || "Kurulumu tamamlamadan önce gerçek yerel bileşenleri test edin.")
                                }
                            }
                            ActionButton {
                                objectName: "wizardRunVerifyBtn"
                                text: (wizard.wiz && wizard.wiz.verifyBusy) ? "Doğrulanıyor…" : "Tekrar doğrula"
                                glyph: "refresh"
                                accentFill: true
                                compact: true
                                enabled: !(wizard.wiz && wizard.wiz.verifyBusy)
                                onClicked: if (wizard.wiz) wizard.wiz.runVerification()
                            }
                        }

                        UiBusy {
                            visible: Boolean(wizard.wiz && wizard.wiz.verifyBusy)
                            running: visible
                            Layout.alignment: Qt.AlignHCenter
                            Layout.preferredWidth: 26; Layout.preferredHeight: 26
                        }

                        Repeater {
                            model: wizard.verifyItems
                            delegate: Rectangle {
                                required property var modelData
                                objectName: "wizardVerifyItem_" + modelData.id
                                Layout.fillWidth: true
                                implicitHeight: vRow.implicitHeight + 14
                                radius: 10
                                color: theme.surface
                                border.color: modelData.status === "pass"
                                    ? theme.borderSubtle
                                    : (modelData.status === "fail" ? theme.dangerBorder : (modelData.status === "pending_manual" ? theme.accentBorder : theme.warning))
                                RowLayout {
                                    id: vRow
                                    anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 10 }
                                    spacing: 10
                                    LineIcon {
                                        Layout.preferredWidth: 16; Layout.preferredHeight: 16
                                        kind: modelData.status === "pass" ? "check" : (modelData.status === "pending_manual" ? "lock" : "alert")
                                        ink: modelData.status === "pass" ? theme.success : (modelData.status === "fail" ? theme.danger : (modelData.status === "pending_manual" ? theme.accent : theme.warning))
                                    }
                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 2
                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            Text {
                                                Layout.fillWidth: true
                                                text: modelData.title
                                                textFormat: Text.PlainText
                                                color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold
                                            }
                                            Rectangle {
                                                radius: 6
                                                implicitHeight: 18
                                                implicitWidth: stBadge.implicitWidth + 10
                                                color: theme.background
                                                border.color: modelData.status === "pass" ? theme.success : (modelData.status === "fail" ? theme.danger : (modelData.status === "pending_manual" ? theme.accent : theme.warning))
                                                Text {
                                                    id: stBadge
                                                    anchors.centerIn: parent
                                                    text: modelData.status === "pass"
                                                        ? "Geçti"
                                                        : (modelData.status === "fail"
                                                            ? "Başarısız"
                                                            : (modelData.status === "pending_manual" ? "Elle onay bekliyor" : "Uyarı"))
                                                    color: modelData.status === "pass" ? theme.success : (modelData.status === "fail" ? theme.danger : (modelData.status === "pending_manual" ? theme.accentSoft : theme.warning))
                                                    font.pixelSize: 10; font.weight: Font.Medium
                                                }
                                            }
                                            Text {
                                                visible: modelData.durationMs > 0
                                                text: modelData.durationMs + " ms"
                                                color: theme.subtle; font.pixelSize: 10
                                            }
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: modelData.detail
                                            textFormat: Text.PlainText
                                            wrapMode: Text.WordWrap
                                            color: theme.muted; font.pixelSize: 11
                                        }
                                    }
                                }
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: doneNote.implicitHeight + 16
                            radius: 10
                            color: theme.background
                            border.color: theme.borderSubtle
                            Text {
                                id: doneNote
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 10 }
                                wrapMode: Text.WordWrap
                                color: theme.textSecondary; font.pixelSize: 11
                                text: "Kurulumu tamamladıktan sonra bu sihirbazı dilediğiniz zaman Ayarlar → Genel → Kurulum sihirbazını aç üzerinden yeniden çalıştırabilirsiniz."
                            }
                        }
                    }
                }
            }
        }
    }

    footer: UiDialogActions {
        ActionButton {
            objectName: "wizardSkip"
            text: "Atla"
            quiet: true
            enabled: !(wizard.wiz && wizard.wiz.installBusy)
            onClicked: {
                if (wizard.wiz) wizard.wiz.finish()
                wizard.close()
            }
        }
        ActionButton {
            objectName: "wizardPause"
            text: "Sonra devam et"
            quiet: true
            enabled: !(wizard.wiz && wizard.wiz.installBusy)
            onClicked: {
                if (wizard.wiz) wizard.wiz.pauseForLater()
                wizard.close()
            }
        }
        ActionButton {
            objectName: "wizardBack"
            text: "Geri"
            enabled: wizard.step > 0 && !(wizard.wiz && wizard.wiz.installBusy)
            onClicked: wizard.goToStep(wizard.step - 1)
        }
        ActionButton {
            objectName: "wizardNext"
            accentFill: true
            enabled: !(wizard.wiz && wizard.wiz.installBusy)
            text: wizard.step === wizard.steps.length - 1 ? "Kurulumu tamamla" : "İleri"
            onClicked: {
                if (wizard.step === wizard.steps.length - 1) {
                    if (wizard.wiz) wizard.wiz.finish()
                    wizard.close()
                } else {
                    wizard.goToStep(wizard.step + 1)
                }
            }
        }
    }
}

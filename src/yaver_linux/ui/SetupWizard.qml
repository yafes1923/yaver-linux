import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// 9-step first-run wizard: welcome, compatibility, provider, connection test, search, voice,
// screen/computer control, Muhafız, summary. Modern obsidian/anthracite/cyan Turkish wizard with hardware detection,
// Mandatory/Recommended/Optional component tiers, safe user-space install + rollback,
// free vs paid AI & search guides, voice/mic/speaker/wake-word, Muhafız/Portal permissions,
// resumable state, and final-stage real operational verification.
UiDialog {
    id: wizard
    objectName: "setupWizard"
    title: "Yaver Linux Kurulum Sihirbazı"
    glyph: "bulb"
    // Uygulama penceresini doldurur; içerik geniş ekranda okunur genişlikte ortalanır.
    width: parent ? parent.width : 860
    height: parent ? parent.height : 700
    closePolicy: Popup.NoAutoClose
    anchors.centerIn: parent
    padding: 0
    topPadding: 0
    bottomPadding: 0
    leftPadding: 0
    rightPadding: 0

    // Scoped dark navy / anthracite palette local to SetupWizard (shared palette untouched)
    readonly property QtObject wizPalette: QtObject {
        readonly property color bgDeep: "#080F1E"
        readonly property color bgMid: "#0E172B"
        readonly property color headerBg: "#0A1224"
        readonly property color sidebarBg: "#111C33"
        readonly property color sidebarBorder: "#1E2E4E"
        readonly property color cardBg: "#121E36"
        readonly property color cardBgAlt: "#0D1629"
        readonly property color cardSelectedBg: "#162B52"
        readonly property color cardBorder: "#1F3154"
        readonly property color cardBorderHover: "#2E4674"
        readonly property color accentBlue: "#2563EB"
        readonly property color accentBlueHover: "#3B82F6"
        readonly property color accentBluePressed: "#1D4ED8"
        readonly property color accentSoft: "#93C5FD"
        readonly property color textPrimary: "#F8FAFC"
        readonly property color textSecondary: "#CBD5E1"
        readonly property color textMuted: "#94A3B8"
        readonly property color textSubtle: "#64748B"
        readonly property color success: "#34D399"
        readonly property color warning: "#F5B942"
        readonly property color danger: "#F87171"
        readonly property color dangerBg: "#2C1620"
        readonly property color dangerBorder: "#7F1D1D"
    }

    readonly property var wiz: typeof setupWizard !== "undefined" ? setupWizard : null
    readonly property var appBackend: typeof backend !== "undefined" ? backend : null
    readonly property var steps: (wiz && wiz.stepTitles && wiz.stepTitles.length > 0)
        ? wiz.stepTitles
        : ["Hoş geldiniz", "Uyumluluk", "Sağlayıcı", "Bağlantı", "Arama", "Ses", "Ekran ve kontrol", "Muhafız", "Özet"]
    readonly property var stepIcons: ["home", "settings", "globe", "key", "search", "mic", "screen", "shield", "check"]
    readonly property string wizardVersion: wiz ? wiz.appVersion : ((appBackend && appBackend.about) ? appBackend.about.appVersion : "0.3.0")
    readonly property string selectedProfile: (wiz && wiz.installProfile === "minimal") ? "minimal" : "normal"
    property int step: wiz ? wiz.currentStep : 0
    property string componentFilter: "all"
    property int selectedSearchKeyIdx: 0
    property var expandedComponents: ({})
    property bool welcomeAdvancedOpen: false
    property string infoModalMode: ""
    readonly property int contentMaxWidth: 1020
    readonly property var searchKeyProviders: [
        { id: "serper-search", label: "Google (Serper) · serper.dev" },
        { id: "brave-search", label: "Brave Search · api.search.brave.com" },
        { id: "exa-search", label: "Exa · dashboard.exa.ai" },
        { id: "tavily-search", label: "Tavily · app.tavily.com" }
    ]

    readonly property var feedState: (appBackend && appBackend.automation && appBackend.automation.guardianFeedState) ? appBackend.automation.guardianFeedState : ({})
    readonly property var daemonStatus: (appBackend && appBackend.automation && appBackend.automation.guardianDaemonStatus) ? appBackend.automation.guardianDaemonStatus : ({})
    readonly property var allChecks: (wiz && wiz.checks) ? wiz.checks : []
    readonly property string laterHint: wiz ? wiz.laterInstallHint : ""
    // Honest connection state: "verified" only after a real test (see setup_wizard.connection_summary).
    readonly property var connSummary: (wiz && appBackend)
        ? wiz.connectionSummary(appBackend.chatProvider || "", appBackend.accountTestState || "",
                                Boolean(appBackend.authenticated), Boolean(appBackend.serviceReady),
                                appBackend.apiService || "")
        : ({ verified: false, tone: "muted", provider: "", title: "Sağlayıcı seçilmedi", detail: "" })
    readonly property bool apiFree: Boolean(appBackend && appBackend.apiService === "openrouter_free")
    readonly property bool apiKeySaved: Boolean(appBackend && appBackend.integrations
        && (apiFree ? appBackend.integrations.openrouterFreeConfigured : appBackend.integrations.openaiApiConfigured))

    function searchKeySaved(id) {
        return Boolean(appBackend && appBackend.integrations && appBackend.integrations[id + "Configured"])
    }

    readonly property int savedSearchKeyCount: {
        var n = 0
        for (var i = 0; i < searchKeyProviders.length; i++) {
            if (searchKeySaved(searchKeyProviders[i].id)) n++
        }
        return n
    }

    function isComponentExpanded(id) {
        return Boolean(expandedComponents && expandedComponents[id])
    }

    function toggleComponentExpanded(id) {
        var next = {}
        for (var k in expandedComponents) {
            if (Object.prototype.hasOwnProperty.call(expandedComponents, k) && expandedComponents[k])
                next[k] = true
        }
        if (next[id]) delete next[id]
        else next[id] = true
        expandedComponents = next
    }

    readonly property var componentOrder: [
        "core_runtime", "keys", "sandbox", "portal",
        "chat",
        "voice", "piper_model", "whisper_model",
        "web",
        "ocr",
        "computer_use",
        "documents",
        "guardian", "guardian_feeds",
        "desktop_entry",
        "wakeword_models", "browser", "pocket_tts", "clamav", "root_helpers"
    ]

    function tierRank(tier) {
        return tier === "required" ? 0 : (tier === "recommended" ? 1 : 2)
    }

    function componentOrderIndex(id) {
        var idx = componentOrder.indexOf(id)
        return idx >= 0 ? idx : 999
    }

    function checksByReadyState(wantOk) {
        var out = []
        for (var i = 0; i < allChecks.length; i++) {
            var c = allChecks[i]
            if (componentFilter !== "all" && c.tier !== componentFilter) continue
            if (Boolean(c.ok) === wantOk) out.push(c)
        }
        out.sort(function(a, b) {
            var ta = tierRank(a.tier), tb = tierRank(b.tier)
            if (ta !== tb) return ta - tb
            return componentOrderIndex(a.id) - componentOrderIndex(b.id)
        })
        return out
    }

    // Single source of truth for real step readiness (used by both stepper pills and Summary cards).
    function stepStatus(idx) {
        if (idx === 1) {
            return {
                title: "Uyumluluk ve bileşenler",
                detail: readyChecksCount + "/" + allChecks.length + " hazır" + (missingChecksCount > 0 ? (" · " + missingChecksCount + " eksik") : ""),
                tone: (allChecks.length > 0 && missingChecksCount === 0) ? "success" : (missingRequiredCount > 0 ? "warning" : "muted"),
                action: missingChecksCount > 0 ? "Tamamla" : "Görüntüle"
            }
        }
        if (idx === 2) {
            var selected = Boolean(appBackend && appBackend.chatProvider)
            return {
                title: "Sağlayıcı",
                detail: selected ? (connSummary.provider || "Seçildi") : "Seçilmedi",
                tone: connSummary.verified ? "success" : "muted",
                action: selected ? "Değiştir" : "Seç"
            }
        }
        if (idx === 3) {
            return {
                title: "Yapay zekâ bağlantısı",
                detail: (connSummary.provider ? (connSummary.provider + " · ") : "") + (connSummary.title || "Doğrulanmadı"),
                tone: connSummary.verified ? connSummary.tone : "warning",
                action: connSummary.verified ? "Görüntüle" : "Bağlan"
            }
        }
        if (idx === 4) {
            return {
                title: "İnternet araması",
                detail: savedSearchKeyCount > 0
                    ? (savedSearchKeyCount + " arama anahtarı kayıtlı")
                    : "Ücretsiz arama hazır (anahtar isteğe bağlı)",
                tone: "success",
                action: "Düzenle"
            }
        }
        if (idx === 5) {
            var voiceOn = Boolean(appBackend && appBackend.voice && appBackend.voice.enabled)
            var voiceReady = checkOk("voice")
            return {
                title: "Sesli iletişim",
                detail: voiceOn
                    ? (voiceReady ? "Açık · ses motoru hazır" : "Açık · ses bileşenleri eksik")
                    : "Kapalı (isteğe bağlı)",
                tone: voiceOn ? (voiceReady ? "success" : "warning") : "muted",
                action: (voiceOn && !voiceReady) ? "Tamamla" : "Düzenle"
            }
        }
        if (idx === 6) {
            return {
                title: "Ekran ve kontrol",
                detail: "Ekran paylaşımı: " + ((appBackend && appBackend.screenSharingAllowed) ? "izinli (KDE onayıyla)" : "kapalı"),
                tone: "muted",
                action: "Düzenle"
            }
        }
        if (idx === 7) {
            var guardOn = Boolean(appBackend && appBackend.automation && appBackend.automation.guardianEnabled)
            return {
                title: "Muhafız",
                detail: guardOn ? "Açık (yerel izleme)" : "Kapalı",
                tone: guardOn ? "success" : "muted",
                action: "Düzenle"
            }
        }
        return { title: steps[idx] || "", detail: "", tone: "unknown", action: "" }
    }

    readonly property var summarySteps: [1, 3, 4, 5, 6, 7]

    readonly property int missingChecksCount: Math.max(0, allChecks.length - readyChecksCount)
    readonly property int missingRequiredCount: {
        var n = 0
        for (var i = 0; i < allChecks.length; i++) {
            if (allChecks[i].tier === "required" && !allChecks[i].ok) n++
        }
        return n
    }

    function toneColor(tone) {
        return tone === "success" ? wizPalette.success : (tone === "warning" ? wizPalette.warning : (tone === "danger" ? wizPalette.danger : wizPalette.textSecondary))
    }

    function providerSelected(g) {
        if (!appBackend || !g.providerId) return false
        if (appBackend.chatProvider !== g.providerId) return false
        return !g.apiService || appBackend.apiService === g.apiService
    }

    function selectProvider(g) {
        if (!appBackend || !g.providerId) return
        if (appBackend.chatProvider !== g.providerId) appBackend.setChatProvider(g.providerId)
        if (g.apiService && appBackend.apiService !== g.apiService) appBackend.setApiService(g.apiService)
    }
    readonly property var verifyResult: (wiz && wiz.verificationResult) ? wiz.verificationResult : ({})
    readonly property var verifyItems: (wiz && wiz.verificationItems) ? wiz.verificationItems : []
    readonly property int readyChecksCount: {
        var n = 0
        for (var i = 0; i < allChecks.length; i++) if (allChecks[i].ok) n++
        return n
    }
    function checkOk(checkId) {
        for (var i = 0; i < allChecks.length; i++) if (allChecks[i].id === checkId) return !!allChecks[i].ok
        return true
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

    function goToStep(idx) {
        var clamped = Math.max(0, Math.min(steps.length - 1, idx))
        step = clamped
        if (clamped === 5 && appBackend && appBackend.voice)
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

    background: Rectangle {
        color: wizPalette.bgDeep
        gradient: Gradient {
            GradientStop { position: 0.0; color: wizPalette.bgMid }
            GradientStop { position: 1.0; color: wizPalette.bgDeep }
        }
        Canvas {
            id: wizWaveCanvas
            anchors.fill: parent
            onWidthChanged: requestPaint()
            onHeightChanged: requestPaint()
            onPaint: {
                const ctx = getContext("2d")
                ctx.reset()
                const w = width
                const h = height
                if (w <= 0 || h <= 0) return

                const glow = ctx.createRadialGradient(w * 0.88, h * 0.96, 12, w * 0.82, h * 0.92, Math.max(w, h) * 0.44)
                glow.addColorStop(0.0, "rgba(37, 99, 235, 0.16)")
                glow.addColorStop(0.55, "rgba(29, 78, 216, 0.06)")
                glow.addColorStop(1.0, "rgba(8, 15, 30, 0.0)")
                ctx.fillStyle = glow
                ctx.fillRect(0, 0, w, h)

                function drawWave(ctrl1X, ctrl1Y, ctrl2X, ctrl2Y, endY, fillAlpha, strokeAlpha, lineW) {
                    ctx.beginPath()
                    ctx.moveTo(w * 0.28, h)
                    ctx.bezierCurveTo(w * ctrl1X, h * ctrl1Y, w * ctrl2X, h * ctrl2Y, w, h * endY)
                    ctx.lineTo(w, h)
                    ctx.closePath()
                    const g = ctx.createLinearGradient(w * 0.35, h, w, h * endY)
                    g.addColorStop(0.0, "rgba(29, 78, 216, " + (fillAlpha * 0.45) + ")")
                    g.addColorStop(0.6, "rgba(37, 99, 235, " + fillAlpha + ")")
                    g.addColorStop(1.0, "rgba(96, 165, 250, " + (fillAlpha * 1.15) + ")")
                    ctx.fillStyle = g
                    ctx.fill()

                    ctx.beginPath()
                    ctx.moveTo(w * 0.28, h)
                    ctx.bezierCurveTo(w * ctrl1X, h * ctrl1Y, w * ctrl2X, h * ctrl2Y, w, h * endY)
                    ctx.strokeStyle = "rgba(147, 197, 253, " + strokeAlpha + ")"
                    ctx.lineWidth = lineW
                    ctx.stroke()
                }

                drawWave(0.50, 0.92, 0.72, 0.68, 0.60, 0.10, 0.20, 1.5)
                drawWave(0.56, 0.96, 0.76, 0.76, 0.72, 0.13, 0.24, 1.2)
                drawWave(0.64, 0.99, 0.84, 0.84, 0.82, 0.16, 0.28, 1.0)
            }
        }
    }

    header: Rectangle {
        implicitHeight: 44
        color: wizPalette.headerBg
        Rectangle {
            anchors { left: parent.left; right: parent.right; bottom: parent.bottom }
            height: 1
            color: wizPalette.sidebarBorder
        }
        RowLayout {
            anchors { fill: parent; leftMargin: 16; rightMargin: 12 }
            spacing: 10
            Image {
                Layout.preferredWidth: 20
                Layout.preferredHeight: 20
                source: Qt.resolvedUrl("../assets/yaver-linux.png")
                sourceSize.width: 40
                sourceSize.height: 40
                fillMode: Image.PreserveAspectFit
                smooth: true
                mipmap: true
            }
            Text {
                Layout.fillWidth: true
                text: "Yaver Linux — Kurulum Sihirbazı"
                textFormat: Text.PlainText
                color: wizPalette.textPrimary
                font.pixelSize: 13
                font.weight: Font.DemiBold
                elide: Text.ElideRight
            }
            Rectangle {
                objectName: "wizardHeaderCloseBtn"
                width: 28
                height: 28
                radius: 6
                color: headerCloseMouse.containsMouse ? wizPalette.sidebarBorder : "transparent"
                Accessible.role: Accessible.Button
                Accessible.name: "İlerlemeyi kaydet ve kapat"
                LineIcon {
                    anchors.centerIn: parent
                    width: 14
                    height: 14
                    kind: "close"
                    ink: headerCloseMouse.containsMouse ? wizPalette.textPrimary : wizPalette.textMuted
                }
                MouseArea {
                    id: headerCloseMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    enabled: !(wizard.wiz && wizard.wiz.installBusy)
                    onClicked: {
                        if (wizard.wiz) wizard.wiz.pauseForLater()
                        wizard.close()
                    }
                }
            }
        }
    }

    contentItem: RowLayout {
        spacing: 0

        // 1. Left vertical sidebar (steps with connector lines + version/license/release notes footer)
        Rectangle {
            objectName: "wizardSidebar"
            Layout.fillHeight: true
            Layout.preferredWidth: wizard.width < 880 ? 196 : 232
            color: wizPalette.sidebarBg

            Rectangle {
                anchors { top: parent.top; bottom: parent.bottom; right: parent.right }
                width: 1
                color: wizPalette.sidebarBorder
            }

            ColumnLayout {
                anchors { fill: parent; topMargin: 16; bottomMargin: 14; leftMargin: 12; rightMargin: 12 }
                spacing: 4

                Repeater {
                    model: wizard.steps
                    delegate: Item {
                        id: stepPill
                        required property int index
                        required property string modelData
                        objectName: "wizardStepPill_" + index
                        readonly property bool active: index === wizard.step
                        readonly property bool visited: index < wizard.step
                        readonly property var st: wizard.stepStatus(index)
                        readonly property bool reallyDone: visited && st.tone === "success"
                        readonly property bool hasWarning: visited && st.tone === "warning"
                        Layout.fillWidth: true
                        implicitHeight: 38
                        activeFocusOnTab: !(wizard.wiz && wizard.wiz.installBusy)
                        Accessible.role: Accessible.Button
                        Accessible.name: (index + 1) + ". " + modelData + (active ? " (şu anki adım)" : (reallyDone ? " (tamam)" : (hasWarning ? " (eksik veya doğrulanmadı)" : (visited ? " (gezildi)" : ""))))
                        Keys.onReturnPressed: if (!(wizard.wiz && wizard.wiz.installBusy)) wizard.goToStep(index)
                        Keys.onSpacePressed: if (!(wizard.wiz && wizard.wiz.installBusy)) wizard.goToStep(index)

                        // Vertical connector line between circular step nodes
                        Rectangle {
                            visible: stepPill.index < wizard.steps.length - 1
                            z: 0
                            x: 20.5
                            y: 31
                            width: 1.5
                            height: 18
                            color: stepPill.visited ? wizPalette.accentBlue : wizPalette.sidebarBorder
                        }

                        Rectangle {
                            z: 1
                            anchors.fill: parent
                            radius: 10
                            gradient: stepPill.active ? activeStepGrad : null
                            color: stepPill.active ? wizPalette.accentBlue : (pillMouse.containsMouse ? "#172542" : "transparent")
                            border.width: stepPill.activeFocus ? 1.5 : 0
                            border.color: wizPalette.accentSoft
                            Gradient {
                                id: activeStepGrad
                                orientation: Gradient.Horizontal
                                GradientStop { position: 0.0; color: "#2563EB" }
                                GradientStop { position: 1.0; color: "#1D4ED8" }
                            }

                            RowLayout {
                                anchors { fill: parent; leftMargin: 9; rightMargin: 10 }
                                spacing: 10

                                Rectangle {
                                    Layout.preferredWidth: 24
                                    Layout.preferredHeight: 24
                                    radius: 12
                                    color: stepPill.active
                                        ? "#1D4ED8"
                                        : (stepPill.reallyDone ? "#11333A" : (stepPill.hasWarning ? "#332814" : "#152340"))
                                    border.width: 1.2
                                    border.color: stepPill.active
                                        ? "#93C5FD"
                                        : (stepPill.reallyDone ? wizPalette.success : (stepPill.hasWarning ? wizPalette.warning : (stepPill.visited ? wizPalette.accentBlue : "#2A3E66")))

                                    LineIcon {
                                        anchors.centerIn: parent
                                        width: 12
                                        height: 12
                                        kind: (!stepPill.active && stepPill.reallyDone)
                                            ? "check"
                                            : (wizard.stepIcons[stepPill.index] || "info")
                                        ink: stepPill.active
                                            ? "#FFFFFF"
                                            : (stepPill.reallyDone ? wizPalette.success : (stepPill.hasWarning ? wizPalette.warning : (stepPill.visited ? wizPalette.accentSoft : wizPalette.textMuted)))
                                    }
                                }

                                Text {
                                    Layout.fillWidth: true
                                    text: stepPill.modelData
                                    textFormat: Text.PlainText
                                    elide: Text.ElideRight
                                    color: stepPill.active
                                        ? "#FFFFFF"
                                        : (stepPill.reallyDone ? wizPalette.textPrimary : (stepPill.hasWarning ? wizPalette.warning : (stepPill.visited ? wizPalette.textSecondary : wizPalette.textMuted)))
                                    font.pixelSize: 13
                                    font.weight: stepPill.active ? Font.DemiBold : Font.Medium
                                }
                            }
                        }

                        MouseArea {
                            id: pillMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            enabled: !(wizard.wiz && wizard.wiz.installBusy)
                            onClicked: wizard.goToStep(stepPill.index)
                        }
                    }
                }

                Item { Layout.fillHeight: true }

                Rectangle {
                    Layout.fillWidth: true
                    height: 1
                    color: wizPalette.sidebarBorder
                    Layout.bottomMargin: 6
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    Layout.leftMargin: 6
                    Layout.rightMargin: 6
                    spacing: 4

                    Text {
                        objectName: "wizardSidebarVersion"
                        text: "Yaver v" + wizard.wizardVersion
                        textFormat: Text.PlainText
                        color: wizPalette.textSecondary
                        font.pixelSize: 12
                        font.weight: Font.Medium
                    }

                    Row {
                        spacing: 6
                        Text {
                            objectName: "wizardLicenseLink"
                            text: "Lisans"
                            color: licMouse.containsMouse ? wizPalette.accentSoft : wizPalette.textMuted
                            font.pixelSize: 12
                            font.underline: true
                            Accessible.role: Accessible.Link
                            Accessible.name: "Lisans bilgilerini görüntüle"
                            MouseArea {
                                id: licMouse
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    wizard.infoModalMode = "license"
                                    wizInfoDialog.open()
                                }
                            }
                        }
                        Text {
                            text: "•"
                            color: wizPalette.textSubtle
                            font.pixelSize: 12
                        }
                        Text {
                            objectName: "wizardReleaseNotesLink"
                            text: "Sürüm Notları"
                            color: notesMouse.containsMouse ? wizPalette.accentSoft : wizPalette.textMuted
                            font.pixelSize: 12
                            font.underline: true
                            Accessible.role: Accessible.Link
                            Accessible.name: "Sürüm notlarını görüntüle"
                            MouseArea {
                                id: notesMouse
                                anchors.fill: parent
                                hoverEnabled: true
                                cursorShape: Qt.PointingHandCursor
                                onClicked: {
                                    wizard.infoModalMode = "notes"
                                    wizInfoDialog.open()
                                }
                            }
                        }
                    }
                }
            }
        }

        // 2. Right main workspace (status bar + feedback banner + 9-step StackLayout)
        ColumnLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: theme.spaceSmall

            Item {
                Layout.fillWidth: true
                Layout.fillHeight: true

                ColumnLayout {
                    anchors { fill: parent; topMargin: 16; bottomMargin: 10; leftMargin: wizard.width < 880 ? 16 : 28; rightMargin: wizard.width < 880 ? 16 : 28 }
                    spacing: theme.spaceSmall

                    // Top compact progress & step counter
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 6
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: theme.spaceSmall
                            Text {
                                objectName: "wizardStepCounter"
                                text: "Adım " + (wizard.step + 1) + " / " + wizard.steps.length + " · " + wizard.steps[wizard.step]
                                color: wizPalette.textSecondary
                                font.pixelSize: 12
                                font.weight: Font.DemiBold
                            }
                            Rectangle {
                                visible: Boolean(wizard.wiz && wizard.wiz.resumed)
                                radius: 6
                                implicitHeight: 22
                                implicitWidth: resumeLbl.implicitWidth + 14
                                color: wizPalette.cardSelectedBg
                                border.width: 1
                                border.color: wizPalette.accentBlue
                                Text {
                                    id: resumeLbl
                                    anchors.centerIn: parent
                                    text: "Kaldığı yerden devam"
                                    color: wizPalette.accentSoft
                                    font.pixelSize: 12
                                    font.weight: Font.Medium
                                }
                            }
                            Item { Layout.fillWidth: true }
                            Rectangle {
                                visible: wizard.allChecks.length > 0
                                radius: 6
                                implicitHeight: 22
                                implicitWidth: compChipLbl.implicitWidth + 14
                                color: wizPalette.cardBg
                                border.width: 1
                                border.color: wizard.missingRequiredCount > 0 ? wizPalette.warning : wizPalette.cardBorder
                                Text {
                                    id: compChipLbl
                                    anchors.centerIn: parent
                                    text: wizard.readyChecksCount + "/" + wizard.allChecks.length + " bileşen hazır"
                                    color: wizard.missingRequiredCount > 0 ? wizPalette.warning : wizPalette.textSecondary
                                    font.pixelSize: 12
                                    font.weight: Font.Medium
                                }
                            }
                        }
                        ProgressBar {
                            id: stepProgressBar
                            Layout.fillWidth: true
                            from: 0
                            to: Math.max(1, wizard.steps.length - 1)
                            value: wizard.step
                            implicitHeight: 6
                            background: Rectangle {
                                radius: 3
                                color: wizPalette.cardBg
                                border.width: 1
                                border.color: wizPalette.sidebarBorder
                            }
                            contentItem: Item {
                                clip: true
                                Rectangle {
                                    width: parent.width * stepProgressBar.visualPosition
                                    height: parent.height
                                    radius: 3
                                    color: wizPalette.accentBlue
                                }
                            }
                        }
                    }

                    // Live status / error / rollback banner (shown only when present)
                    Rectangle {
                        objectName: "wizardFeedbackBanner"
                        readonly property string errMsg: wizard.wiz ? wizard.wiz.lastError : ""
                        readonly property string noteMsg: wizard.wiz ? wizard.wiz.lastNotice : ""
                        visible: errMsg.length > 0 || noteMsg.length > 0
                        Layout.fillWidth: true
                        implicitHeight: fbRow.implicitHeight + 14
                        radius: theme.radiusControl
                        color: errMsg.length > 0 ? wizPalette.dangerBg : wizPalette.cardSelectedBg
                        border.width: 1
                        border.color: errMsg.length > 0 ? wizPalette.dangerBorder : wizPalette.accentBlue
                        RowLayout {
                            id: fbRow
                            anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 10 }
                            spacing: theme.spaceSmall
                            LineIcon {
                                Layout.preferredWidth: 16; Layout.preferredHeight: 16
                                kind: parent.parent.errMsg.length > 0 ? "alert" : "info"
                                ink: parent.parent.errMsg.length > 0 ? wizPalette.danger : wizPalette.accentSoft
                            }
                            Text {
                                objectName: "wizardFeedbackText"
                                Layout.fillWidth: true
                                wrapMode: Text.WordWrap
                                textFormat: Text.PlainText
                                text: parent.parent.errMsg.length > 0 ? parent.parent.errMsg : parent.parent.noteMsg
                                color: parent.parent.errMsg.length > 0 ? wizPalette.danger : wizPalette.textPrimary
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

                    // Main 9-step scrollable viewport
                    Item {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        Layout.minimumHeight: 200
                        clip: true

                        StackLayout {
                            anchors.fill: parent
                            currentIndex: wizard.step

                // =============================================================
                // STEP 0 — HOŞ GELDİNİZ (Modern KDE Plasma dark navy karşılama)
                // =============================================================
                UiScrollView {
                    id: welcomeScroll
                    clip: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        id: welcomeRoot
                        width: Math.max(240, welcomeScroll.availableWidth - 6)
                        spacing: 16

                        GridLayout {
                            Layout.fillWidth: true
                            Layout.topMargin: welcomeRoot.width >= 660 ? 12 : 4
                            columns: welcomeRoot.width >= 660 ? 2 : 1
                            columnSpacing: 28
                            rowSpacing: 20

                            // Left column: Yaver brand, Hoş Geldiniz, profile cards, Kurulumu Başlat, Gelişmiş Ayarlar
                            ColumnLayout {
                                Layout.fillWidth: true
                                Layout.alignment: Qt.AlignTop
                                spacing: 14

                                RowLayout {
                                    spacing: 12
                                    Image {
                                        Layout.preferredWidth: 42
                                        Layout.preferredHeight: 42
                                        source: Qt.resolvedUrl("../assets/yaver-linux.png")
                                        sourceSize.width: 84
                                        sourceSize.height: 84
                                        fillMode: Image.PreserveAspectFit
                                        smooth: true
                                        mipmap: true
                                    }
                                    Text {
                                        text: "Yaver"
                                        color: wizPalette.textPrimary
                                        font.pixelSize: 22
                                        font.weight: Font.Bold
                                    }
                                }

                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 6
                                    Text {
                                        objectName: "wizardWelcomeTitle"
                                        text: "Hoş Geldiniz"
                                        color: wizPalette.textPrimary
                                        font.pixelSize: theme.fontGreeting
                                        font.weight: Font.Bold
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        wrapMode: Text.WordWrap
                                        color: wizPalette.textSecondary
                                        font.pixelSize: 13
                                        lineHeight: 1.4
                                        text: "Yaver'i sisteminize kurarak yapay zekâ destekli masaüstü asistanınızı kullanmaya başlayın."
                                    }
                                }

                                // Two profile cards: Önerilen Kurulum (default) & Minimal Kurulum
                                component ProfileChoiceCard : Rectangle {
                                    id: profileCard
                                    required property string profileKey
                                    required property string profileTitle
                                    required property string profileText
                                    readonly property bool chosen: wizard.selectedProfile === profileKey
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    implicitHeight: profileCol.implicitHeight + 28
                                    radius: 12
                                    color: chosen ? wizPalette.cardSelectedBg : wizPalette.cardBg
                                    border.width: chosen ? 1.5 : 1
                                    border.color: chosen ? wizPalette.accentBlue : (cardHover.containsMouse ? wizPalette.cardBorderHover : wizPalette.cardBorder)
                                    activeFocusOnTab: !(wizard.wiz && wizard.wiz.installBusy)
                                    Accessible.role: Accessible.RadioButton
                                    Accessible.name: profileTitle + (chosen ? " (seçili)" : "")
                                    Keys.onReturnPressed: if (wizard.wiz) wizard.wiz.setInstallProfile(profileKey)
                                    Keys.onSpacePressed: if (wizard.wiz) wizard.wiz.setInstallProfile(profileKey)

                                    ColumnLayout {
                                        id: profileCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                                        spacing: 8

                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 12

                                            Rectangle {
                                                width: 18
                                                height: 18
                                                radius: 9
                                                color: profileCard.chosen ? wizPalette.accentBlue : "transparent"
                                                border.width: 1.5
                                                border.color: profileCard.chosen ? wizPalette.accentSoft : wizPalette.textSubtle
                                                Rectangle {
                                                    visible: profileCard.chosen
                                                    anchors.centerIn: parent
                                                    width: 7
                                                    height: 7
                                                    radius: 3.5
                                                    color: "#FFFFFF"
                                                }
                                            }

                                            LineIcon {
                                                visible: profileCard.profileKey !== "minimal"
                                                width: 18
                                                height: 18
                                                kind: "layers"
                                                ink: wizPalette.textPrimary
                                            }

                                            Canvas {
                                                visible: profileCard.profileKey === "minimal"
                                                width: 18
                                                height: 18
                                                onPaint: {
                                                    const c = getContext("2d")
                                                    c.reset()
                                                    c.scale(width / 24, height / 24)
                                                    c.strokeStyle = wizPalette.textPrimary
                                                    c.lineWidth = 1.7
                                                    c.lineCap = "round"
                                                    c.lineJoin = "round"
                                                    c.beginPath()
                                                    c.moveTo(19, 5)
                                                    c.bezierCurveTo(11, 5, 5, 10, 5, 17)
                                                    c.bezierCurveTo(5, 18.5, 6, 19, 7, 19)
                                                    c.bezierCurveTo(14, 19, 19, 13, 19, 5)
                                                    c.closePath()
                                                    c.stroke()
                                                    c.beginPath()
                                                    c.moveTo(4, 20)
                                                    c.quadraticCurveTo(10, 14, 15, 9)
                                                    c.stroke()
                                                }
                                            }

                                            Item { Layout.fillWidth: true }
                                        }

                                        Text {
                                            Layout.fillWidth: true
                                            wrapMode: Text.WordWrap
                                            text: profileCard.profileTitle
                                            color: wizPalette.textPrimary
                                            font.pixelSize: 15
                                            font.weight: Font.DemiBold
                                        }

                                        Text {
                                            Layout.fillWidth: true
                                            wrapMode: Text.WordWrap
                                            text: profileCard.profileText
                                            color: wizPalette.textSecondary
                                            font.pixelSize: 12
                                            lineHeight: 1.35
                                        }
                                    }

                                    MouseArea {
                                        id: cardHover
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        enabled: !(wizard.wiz && wizard.wiz.installBusy)
                                        onClicked: if (wizard.wiz) wizard.wiz.setInstallProfile(profileCard.profileKey)
                                    }
                                }

                                GridLayout {
                                    objectName: "wizardInstallProfiles"
                                    Layout.fillWidth: true
                                    Layout.topMargin: 4
                                    columns: width >= 380 ? 2 : 1
                                    columnSpacing: 12
                                    rowSpacing: 10

                                    ProfileChoiceCard {
                                        objectName: "wizardProfile_normal"
                                        profileKey: "normal"
                                        profileTitle: "Önerilen Kurulum"
                                        profileText: "Tüm özellikler, güvenlik ve sistem entegrasyonu ile tam kurulum."
                                    }

                                    ProfileChoiceCard {
                                        objectName: "wizardProfile_minimal"
                                        profileKey: "minimal"
                                        profileTitle: "Minimal Kurulum"
                                        profileText: "Daha az kaynak kullanımı, temel özellikler."
                                    }
                                }

                                // Primary blue action button: Kurulumu Başlat
                                Rectangle {
                                    id: startSetupBtn
                                    objectName: "wizardStartSetupBtn"
                                    Layout.alignment: Qt.AlignHCenter
                                    Layout.topMargin: 6
                                    implicitWidth: Math.max(240, startBtnRow.implicitWidth + 56)
                                    implicitHeight: 44
                                    radius: 10
                                    gradient: Gradient {
                                        GradientStop { position: 0.0; color: startBtnMouse.containsMouse ? wizPalette.accentBlueHover : wizPalette.accentBlue }
                                        GradientStop { position: 1.0; color: startBtnMouse.pressed ? wizPalette.accentBluePressed : "#1D4ED8" }
                                    }
                                    border.width: startSetupBtn.activeFocus ? 1.5 : 1
                                    border.color: startSetupBtn.activeFocus ? "#FFFFFF" : "#3B82F6"
                                    activeFocusOnTab: !(wizard.wiz && wizard.wiz.installBusy)
                                    Accessible.role: Accessible.Button
                                    Accessible.name: "Kurulumu Başlat"
                                    Keys.onReturnPressed: startBtnMouse.triggerStart()
                                    Keys.onSpacePressed: startBtnMouse.triggerStart()

                                    Row {
                                        id: startBtnRow
                                        anchors.centerIn: parent
                                        spacing: 10
                                        Canvas {
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: 18
                                            height: 18
                                            onPaint: {
                                                const c = getContext("2d")
                                                c.reset()
                                                c.scale(width / 24, height / 24)
                                                c.strokeStyle = "#FFFFFF"
                                                c.lineWidth = 1.9
                                                c.lineCap = "round"
                                                c.lineJoin = "round"
                                                c.beginPath()
                                                c.moveTo(12, 4)
                                                c.lineTo(12, 15)
                                                c.moveTo(7.5, 10.5)
                                                c.lineTo(12, 15)
                                                c.lineTo(16.5, 10.5)
                                                c.moveTo(4, 16.5)
                                                c.lineTo(4, 19.5)
                                                c.lineTo(20, 19.5)
                                                c.lineTo(20, 16.5)
                                                c.stroke()
                                            }
                                        }
                                        Text {
                                            anchors.verticalCenter: parent.verticalCenter
                                            text: "Kurulumu Başlat"
                                            color: "#FFFFFF"
                                            font.pixelSize: 15
                                            font.weight: Font.DemiBold
                                        }
                                    }

                                    MouseArea {
                                        id: startBtnMouse
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        enabled: !(wizard.wiz && wizard.wiz.installBusy)
                                        function triggerStart() {
                                            if (wizard.wiz) wizard.wiz.chooseProfile(wizard.selectedProfile)
                                            wizard.goToStep(1)
                                        }
                                        onClicked: triggerStart()
                                    }
                                }

                                // Separate Gelişmiş Ayarlar entry
                                Rectangle {
                                    objectName: "wizardWelcomeAdvancedBtn"
                                    Layout.alignment: Qt.AlignHCenter
                                    implicitWidth: advBtnRow.implicitWidth + 24
                                    implicitHeight: 32
                                    radius: 8
                                    color: advBtnMouse.containsMouse ? "#152340" : "transparent"
                                    activeFocusOnTab: true
                                    Accessible.role: Accessible.Button
                                    Accessible.name: "Gelişmiş Ayarlar"
                                    Keys.onReturnPressed: wizard.welcomeAdvancedOpen = !wizard.welcomeAdvancedOpen
                                    Keys.onSpacePressed: wizard.welcomeAdvancedOpen = !wizard.welcomeAdvancedOpen
                                    Row {
                                        id: advBtnRow
                                        anchors.centerIn: parent
                                        spacing: 8
                                        LineIcon {
                                            anchors.verticalCenter: parent.verticalCenter
                                            width: 15
                                            height: 15
                                            kind: "settings"
                                            ink: wizPalette.textSecondary
                                        }
                                        Text {
                                            anchors.verticalCenter: parent.verticalCenter
                                            text: "Gelişmiş Ayarlar"
                                            color: wizPalette.textSecondary
                                            font.pixelSize: 13
                                            font.weight: Font.Medium
                                        }
                                    }
                                    MouseArea {
                                        id: advBtnMouse
                                        anchors.fill: parent
                                        hoverEnabled: true
                                        cursorShape: Qt.PointingHandCursor
                                        onClicked: wizard.welcomeAdvancedOpen = !wizard.welcomeAdvancedOpen
                                    }
                                }

                                // Expandable Gelişmiş Ayarlar section (optional addressName + direct component inspection)
                                Rectangle {
                                    objectName: "wizardWelcomeAdvancedPanel"
                                    visible: wizard.welcomeAdvancedOpen
                                    Layout.fillWidth: true
                                    implicitHeight: advPanelCol.implicitHeight + 24
                                    radius: 12
                                    color: wizPalette.cardBg
                                    border.width: 1
                                    border.color: wizPalette.cardBorder
                                    ColumnLayout {
                                        id: advPanelCol
                                        anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 12 }
                                        spacing: 8
                                        RowLayout {
                                            Layout.fillWidth: true
                                            Text {
                                                Layout.fillWidth: true
                                                text: "Gelişmiş başlangıç seçenekleri"
                                                color: wizPalette.textPrimary
                                                font.pixelSize: 13
                                                font.weight: Font.DemiBold
                                            }
                                            ActionButton {
                                                objectName: "wizardOpenCompatibilityBtn"
                                                text: "Bileşenleri incele"
                                                compact: true
                                                quiet: true
                                                onClicked: wizard.goToStep(1)
                                            }
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            wrapMode: Text.WordWrap
                                            color: wizPalette.textSecondary
                                            font.pixelSize: 12
                                            text: "Hitap tercihi (isteğe bağlı, boş bırakabilirsiniz): Yaver size nasıl hitap etsin?"
                                        }
                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            SettingInput {
                                                id: wizardWelcomeAddressInput
                                                objectName: "wizardWelcomeAddressInput"
                                                Layout.fillWidth: true
                                                maximumLength: 60
                                                text: wizard.appBackend ? wizard.appBackend.addressName : ""
                                                placeholderText: "Örn. Enes (isteğe bağlı)"
                                                onAccepted: if (wizard.appBackend) wizard.appBackend.setAddressName(text)
                                            }
                                            ActionButton {
                                                compact: true
                                                text: "Kaydet"
                                                enabled: Boolean(wizard.appBackend)
                                                onClicked: if (wizard.appBackend) wizard.appBackend.setAddressName(wizardWelcomeAddressInput.text)
                                            }
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            wrapMode: Text.WordWrap
                                            color: wizPalette.textMuted
                                            font.pixelSize: 12
                                            text: "Sistem paketleri (Polkit) hiçbir zaman otomatik kurulmaz; gerektiğinde KDE parolanız sorulur. 'Sonra devam et' ile kaldığınız adımdan devam edebilirsiniz."
                                        }
                                    }
                                }
                            }

                            // Right column: thin vertical divider + 3 concise feature summaries
                            RowLayout {
                                Layout.fillWidth: welcomeRoot.width < 660
                                Layout.preferredWidth: welcomeRoot.width >= 660 ? 336 : -1
                                Layout.alignment: Qt.AlignVCenter
                                spacing: 26

                                Rectangle {
                                    visible: welcomeRoot.width >= 660
                                    Layout.preferredWidth: 1
                                    Layout.preferredHeight: 230
                                    color: wizPalette.sidebarBorder
                                }

                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 22
                                    Repeater {
                                        model: [
                                            { icon: "screen", title: "Masaüstü Kontrolü", text: "Uygulamaları kullan, görevleri otomatikleştir" },
                                            { icon: "shield", title: "Güvenlik ve Koruma", text: "Sisteminizi korur, güvenli çalışmayı sağlar" },
                                            { icon: "pulse", title: "Sistem Sağlığı", text: "Performansı izler, sorunları erkenden tespit eder" }
                                        ]
                                        delegate: RowLayout {
                                            required property var modelData
                                            Layout.fillWidth: true
                                            spacing: 14
                                            Rectangle {
                                                Layout.preferredWidth: 40
                                                Layout.preferredHeight: 40
                                                Layout.alignment: Qt.AlignVCenter
                                                radius: 10
                                                color: wizPalette.cardBg
                                                border.width: 1
                                                border.color: wizPalette.cardBorder
                                                LineIcon {
                                                    anchors.centerIn: parent
                                                    width: 18
                                                    height: 18
                                                    kind: modelData.icon
                                                    ink: wizPalette.textSecondary
                                                }
                                            }
                                            ColumnLayout {
                                                Layout.fillWidth: true
                                                spacing: 3
                                                Text {
                                                    Layout.fillWidth: true
                                                    wrapMode: Text.WordWrap
                                                    text: modelData.title
                                                    color: wizPalette.textPrimary
                                                    font.pixelSize: 15
                                                    font.weight: Font.DemiBold
                                                }
                                                Text {
                                                    Layout.fillWidth: true
                                                    wrapMode: Text.WordWrap
                                                    text: modelData.text
                                                    color: wizPalette.textSecondary
                                                    font.pixelSize: 12
                                                    lineHeight: 1.35
                                                }
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                // =============================================================
                // STEP 1 — UYUMLULUK (Sistem/donanım tespiti + Zorunlu/Önerilen/İsteğe bağlı bileşenler)
                // =============================================================
                UiScrollView {
                    id: step0Scroll
                    clip: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: Math.max(240, step0Scroll.availableWidth - 6)
                        spacing: theme.gap

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 4
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: theme.spaceSmall
                                Text {
                                    Layout.fillWidth: true
                                    text: "Kurulum türü ve uyumluluk"
                                    color: wizPalette.textPrimary
                                    font.pixelSize: theme.fontTitle
                                    font.weight: Font.DemiBold
                                }
                                Rectangle {
                                    visible: wizard.allChecks.length > 0
                                    radius: theme.radiusControl
                                    implicitHeight: 24
                                    implicitWidth: missPillTxt.implicitWidth + 16
                                    color: wizard.missingChecksCount > 0 ? wizPalette.cardBg : wizPalette.cardSelectedBg
                                    border.width: 1
                                    border.color: wizard.missingRequiredCount > 0 ? wizPalette.warning : (wizard.missingChecksCount > 0 ? wizPalette.cardBorder : wizPalette.accentBlue)
                                    Text {
                                        id: missPillTxt
                                        anchors.centerIn: parent
                                        text: wizard.missingChecksCount > 0
                                            ? (wizard.missingChecksCount + " eksik · " + wizard.readyChecksCount + " hazır")
                                            : ("Tümü hazır (" + wizard.readyChecksCount + "/" + wizard.allChecks.length + ")")
                                        color: wizard.missingRequiredCount > 0 ? wizPalette.warning : (wizard.missingChecksCount > 0 ? wizPalette.textSecondary : wizPalette.success)
                                        font.pixelSize: theme.fontSmall
                                        font.weight: Font.DemiBold
                                    }
                                }
                            }
                            Text {
                                Layout.fillWidth: true
                                wrapMode: Text.WordWrap
                                color: wizPalette.textSecondary
                                font.pixelSize: theme.fontSmall
                                text: "Seçili kurulum profilini buradan değiştirebilir, eksik kullanıcı alanı bileşenlerini tek tıkla kurabilirsiniz. Sistem paketleri (Polkit) yalnız onayınızla kurulur."
                            }
                        }

                        // Compact selected profile bar (syncs with Step 0 selection)
                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: profBarRow.implicitHeight + 22
                            radius: 12
                            color: wizPalette.cardBg
                            border.width: 1
                            border.color: wizPalette.cardBorder
                            RowLayout {
                                id: profBarRow
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 12 }
                                spacing: 10
                                LineIcon {
                                    Layout.preferredWidth: 18; Layout.preferredHeight: 18
                                    kind: wizard.selectedProfile === "normal" ? "layers" : "sliders"
                                    ink: wizPalette.accentSoft
                                }
                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 2
                                    Text {
                                        text: wizard.selectedProfile === "normal" ? "Seçili profil: Önerilen Kurulum" : "Seçili profil: Minimal Kurulum"
                                        color: wizPalette.textPrimary
                                        font.pixelSize: 13
                                        font.weight: Font.DemiBold
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        wrapMode: Text.WordWrap
                                        color: wizPalette.textSecondary
                                        font.pixelSize: 12
                                        text: wizard.selectedProfile === "normal"
                                            ? (wizard.missingRecommendedInstallableCount === 0
                                                ? "Tüm önerilen kullanıcı alanı bileşenleri hazır."
                                                : (wizard.missingRecommendedInstallableCount + " önerilen kullanıcı alanı bileşeni kurulabilir."))
                                            : "Yalnız çekirdek bileşenler etkin; istediğiniz eklentiyi aşağıdan kurabilirsiniz."
                                    }
                                }
                                ActionButton {
                                    visible: wizard.missingRecommendedInstallableCount > 0
                                    text: "Önerilenleri kur (" + wizard.missingRecommendedInstallableCount + ")"
                                    compact: true
                                    accentFill: true
                                    enabled: !(wizard.wiz && wizard.wiz.installBusy)
                                    onClicked: if (wizard.wiz) wizard.wiz.chooseProfile("normal")
                                }
                                ActionButton {
                                    text: wizard.selectedProfile === "minimal" ? "Önerilen seç" : "Minimal seç"
                                    compact: true
                                    quiet: true
                                    enabled: !(wizard.wiz && wizard.wiz.installBusy)
                                    onClicked: if (wizard.wiz) wizard.wiz.setInstallProfile(wizard.selectedProfile === "minimal" ? "normal" : "minimal")
                                }
                            }
                        }

                        // Live install progress bar + cancel button
                        Rectangle {
                            objectName: "wizardInstallProgressCard"
                            visible: Boolean(wizard.wiz && wizard.wiz.installBusy)
                            Layout.fillWidth: true
                            implicitHeight: progCol.implicitHeight + 20
                            radius: theme.radius
                            color: theme.selectedBg
                            border.width: 1
                            border.color: theme.accent
                            ColumnLayout {
                                id: progCol
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 12 }
                                spacing: theme.spaceSmall
                                RowLayout {
                                    Layout.fillWidth: true
                                    Text {
                                        Layout.fillWidth: true
                                        text: wizard.wiz ? wizard.wiz.installStage : ""
                                        textFormat: Text.PlainText
                                        color: theme.text
                                        font.pixelSize: theme.fontSmall
                                        font.weight: Font.Medium
                                        wrapMode: Text.WordWrap
                                    }
                                    Text {
                                        text: (wizard.wiz ? wizard.wiz.installProgress : 0) + "%"
                                        color: theme.accent
                                        font.pixelSize: theme.fontSmall
                                        font.weight: Font.DemiBold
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

                        Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle }

                        // Components section FIRST after profile choice (missing on top, ready grouped below)
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: theme.spaceSmall
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 2
                                Text {
                                    text: "Bileşenler ve güvenli kurulum"
                                    color: wizPalette.textPrimary
                                    font.pixelSize: theme.fontHeading
                                    font.weight: Font.DemiBold
                                }
                                Text {
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    text: "Eksik bileşenler üstte, hazır olanlar altta listelenir. Bellek, kota, güvenlik, lisans ve 'kurulmazsa' bilgisini görmek için karta tıklayın."
                                    color: theme.textSecondary
                                    font.pixelSize: theme.fontSmall
                                }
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

                        // Grouped component list: missing first, ready grouped at the bottom
                        Repeater {
                            model: [
                                { key: "missing", wantOk: false, title: "Eksik bileşenler", subtitle: "Önce tamamlamanız önerilenler üstte" },
                                { key: "ready", wantOk: true, title: "Hazır bileşenler", subtitle: "Kurulu ve kullanıma hazır" }
                            ]
                            delegate: ColumnLayout {
                                id: stateGroup
                                required property var modelData
                                readonly property var groupItems: wizard.checksByReadyState(modelData.wantOk)
                                visible: groupItems.length > 0
                                Layout.fillWidth: true
                                spacing: 6

                                RowLayout {
                                    Layout.fillWidth: true
                                    Layout.topMargin: stateGroup.modelData.wantOk ? 8 : 2
                                    spacing: theme.spaceSmall
                                    Text {
                                        text: stateGroup.modelData.title + " (" + stateGroup.groupItems.length + ")"
                                        color: stateGroup.modelData.wantOk ? theme.success : theme.warning
                                        font.pixelSize: theme.fontBody
                                        font.weight: Font.DemiBold
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        text: "· " + stateGroup.modelData.subtitle
                                        color: theme.muted
                                        font.pixelSize: 12
                                        elide: Text.ElideRight
                                    }
                                }

                                Repeater {
                                    model: stateGroup.groupItems
                                    delegate: Rectangle {
                                        id: compCard
                                        required property var modelData
                                        objectName: "wizardComponentRow_" + modelData.id
                                        readonly property bool expanded: wizard.isComponentExpanded(modelData.id)
                                        Layout.fillWidth: true
                                        implicitHeight: compMainCol.implicitHeight + 18
                                        radius: theme.radiusControl + 2
                                        color: theme.surface
                                        border.width: compCard.activeFocus ? 2 : 1
                                        border.color: compCard.activeFocus ? theme.accent
                                            : (modelData.ok ? theme.borderSubtle : (modelData.tier === "required" ? theme.warning : theme.border))
                                        activeFocusOnTab: true
                                        Accessible.role: Accessible.Button
                                        Accessible.name: modelData.label + " — " + (modelData.ok ? "Hazır" : "Eksik") + " — " + (compCard.expanded ? "Ayrıntılar açık" : "Ayrıntılar kapalı")
                                        Accessible.description: (modelData.purpose || "") + (compCard.expanded ? " · Kapatmak için Enter veya Boşluk" : " · Açmak için Enter veya Boşluk")
                                        Keys.onReturnPressed: wizard.toggleComponentExpanded(modelData.id)
                                        Keys.onSpacePressed: wizard.toggleComponentExpanded(modelData.id)

                                        ColumnLayout {
                                            id: compMainCol
                                            anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 10 }
                                            spacing: 6

                                            // Always-visible summary row: click toggles details
                                            RowLayout {
                                                Layout.fillWidth: true
                                                spacing: 10

                                                // Clickable area covers icon + label + purpose + chevron
                                                Item {
                                                    Layout.fillWidth: true
                                                    implicitHeight: compSummaryRow.implicitHeight
                                                    RowLayout {
                                                        id: compSummaryRow
                                                        anchors.fill: parent
                                                        spacing: 10
                                                        LineIcon {
                                                            Layout.preferredWidth: 16; Layout.preferredHeight: 16
                                                            Layout.alignment: Qt.AlignTop
                                                            Layout.topMargin: 2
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
                                                                    color: theme.text
                                                                    font.pixelSize: theme.fontSmall
                                                                    font.weight: Font.DemiBold
                                                                }
                                                                Rectangle {
                                                                    radius: 6
                                                                    implicitHeight: 18
                                                                    implicitWidth: tierTagTxt.implicitWidth + 10
                                                                    color: theme.background
                                                                    border.width: 1
                                                                    border.color: modelData.tier === "required" ? theme.accentBorder : theme.borderSubtle
                                                                    Text {
                                                                        id: tierTagTxt
                                                                        anchors.centerIn: parent
                                                                        text: modelData.tierLabel || (modelData.tier === "required" ? "Zorunlu" : (modelData.tier === "recommended" ? "Önerilen" : "İsteğe bağlı"))
                                                                        color: modelData.tier === "required" ? theme.accentSoft : theme.muted
                                                                        font.pixelSize: 12
                                                                    }
                                                                }
                                                                Rectangle {
                                                                    radius: 6
                                                                    implicitHeight: 18
                                                                    implicitWidth: costTxt.implicitWidth + 10
                                                                    color: theme.background
                                                                    border.width: 1
                                                                    border.color: (!modelData.ok && modelData.requiresPolkit) ? theme.warning : theme.borderSubtle
                                                                    Text {
                                                                        id: costTxt
                                                                        anchors.centerIn: parent
                                                                        text: (!modelData.ok && modelData.requiresPolkit) ? "Polkit gerekir" : (modelData.costLabel || "Ücretsiz")
                                                                        color: (!modelData.ok && modelData.requiresPolkit) ? theme.warning : theme.textSecondary
                                                                        font.pixelSize: 12
                                                                    }
                                                                }
                                                            }
                                                            Text {
                                                                objectName: "wizardComponentInfo_" + modelData.id
                                                                visible: Boolean(modelData.purpose)
                                                                Layout.fillWidth: true
                                                                text: modelData.purpose || ""
                                                                textFormat: Text.PlainText
                                                                wrapMode: Text.WordWrap
                                                                color: theme.textSecondary
                                                                font.pixelSize: 12
                                                            }
                                                        }
                                                        LineIcon {
                                                            Layout.preferredWidth: 14; Layout.preferredHeight: 14
                                                            kind: compCard.expanded ? "down" : "right"
                                                            ink: theme.muted
                                                        }
                                                    }
                                                    MouseArea {
                                                        anchors.fill: parent
                                                        cursorShape: Qt.PointingHandCursor
                                                        onClicked: wizard.toggleComponentExpanded(compCard.modelData.id)
                                                    }
                                                }

                                                RowLayout {
                                                    spacing: 6
                                                    ActionButton {
                                                        visible: !modelData.ok && modelData.id === "chat"
                                                        text: "Sağlayıcı seç"
                                                        compact: true
                                                        primary: true
                                                        enabled: !(wizard.wiz && wizard.wiz.installBusy)
                                                        onClicked: wizard.goToStep(2)
                                                    }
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
                                                        objectName: "wizardSystemInstall_" + modelData.id
                                                        visible: Boolean(modelData.systemInstall)
                                                        text: "Kur"; hint: "Sistem parolanız KDE penceresinde sorulur"
                                                        compact: true; primary: true; consent: true
                                                        enabled: !(wizard.wiz && wizard.wiz.installBusy)
                                                        onClicked: wizard.wiz.installSystemPackage(modelData.id)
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
                                                    Text {
                                                        visible: modelData.ok && !modelData.rollbackAvailable
                                                        text: "Hazır"
                                                        color: theme.success
                                                        font.pixelSize: 12
                                                        font.weight: Font.DemiBold
                                                    }
                                                }
                                            }

                                            // Errors always stay visible
                                            Text {
                                                visible: Boolean(modelData.lastError && modelData.lastError.length > 0)
                                                Layout.fillWidth: true
                                                Layout.leftMargin: 26
                                                text: "Son hata: " + modelData.lastError
                                                textFormat: Text.PlainText
                                                wrapMode: Text.WordWrap
                                                color: theme.danger
                                                font.pixelSize: 12
                                            }

                                            // Expandable details (click or Enter/Space) — no info removed
                                            Rectangle {
                                                visible: compCard.expanded
                                                Layout.fillWidth: true
                                                Layout.leftMargin: 26
                                                implicitHeight: detailCol.implicitHeight + 14
                                                radius: theme.radiusControl
                                                color: theme.background
                                                border.width: 1
                                                border.color: theme.borderSubtle
                                                ColumnLayout {
                                                    id: detailCol
                                                    anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 9 }
                                                    spacing: 4
                                                    Text {
                                                        visible: Boolean(modelData.detail)
                                                        Layout.fillWidth: true
                                                        text: "Durum: " + (modelData.detail || "")
                                                        textFormat: Text.PlainText
                                                        wrapMode: Text.WordWrap
                                                        color: theme.textSecondary
                                                        font.pixelSize: 12
                                                    }
                                                    Text {
                                                        visible: Boolean(modelData.without)
                                                        Layout.fillWidth: true
                                                        text: "Kurulmazsa: " + (modelData.without || "")
                                                        textFormat: Text.PlainText
                                                        wrapMode: Text.WordWrap
                                                        color: modelData.ok ? theme.muted : theme.warning
                                                        font.pixelSize: 12
                                                    }
                                                    Text {
                                                        Layout.fillWidth: true
                                                        text: "Bellek: " + (modelData.ram || "—") + " · Kota: " + (modelData.quota || "—") + " · Güvenlik: " + (modelData.security || "—")
                                                        textFormat: Text.PlainText
                                                        wrapMode: Text.WordWrap
                                                        color: theme.subtle
                                                        font.pixelSize: 12
                                                    }
                                                    Text {
                                                        visible: Boolean(modelData.sizeHint || modelData.license)
                                                        Layout.fillWidth: true
                                                        text: (modelData.sizeHint ? ("Boyut: " + modelData.sizeHint) : "")
                                                            + (modelData.sizeHint && modelData.license ? " · " : "")
                                                            + (modelData.license ? ("Lisans: " + modelData.license) : "")
                                                        textFormat: Text.PlainText
                                                        wrapMode: Text.WordWrap
                                                        color: theme.subtle
                                                        font.pixelSize: 12
                                                    }
                                                    RowLayout {
                                                        Layout.fillWidth: true
                                                        Layout.topMargin: 2
                                                        visible: !modelData.ok && !modelData.installable && Boolean(modelData.manualCommand && modelData.manualCommand.length > 0)
                                                        ActionButton {
                                                            objectName: "wizardCopyCmd_" + modelData.id
                                                            text: "Komutu kopyala"
                                                            glyph: "copy"
                                                            compact: true
                                                            quiet: true
                                                            onClicked: if (wizard.wiz) wizard.wiz.copyCommand(modelData.manualCommand)
                                                        }
                                                        Item { Layout.fillWidth: true }
                                                    }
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
                            radius: theme.radiusControl
                            color: theme.background
                            border.width: 1
                            border.color: theme.borderSubtle
                            ColumnLayout {
                                id: histCol
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 10 }
                                spacing: 4
                                Text { text: "Kurulum ve geri alma geçmişi"; color: theme.textSecondary; font.pixelSize: 12; font.weight: Font.DemiBold }
                                Repeater {
                                    model: wizard.wiz ? wizard.wiz.installHistory : []
                                    delegate: Text {
                                        required property var modelData
                                        Layout.fillWidth: true
                                        wrapMode: Text.WordWrap
                                        textFormat: Text.PlainText
                                        color: modelData.ok ? theme.muted : theme.warning
                                        font.pixelSize: 12
                                        text: "• [" + modelData.action + "] " + modelData.componentId + ": " + modelData.detail
                                    }
                                }
                            }
                        }

                        Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle }

                        // Hardware & environment scan
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: theme.spaceMedium
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 2
                                Text {
                                    text: "Sistem ve donanım özeti"
                                    color: wizPalette.textPrimary
                                    font.pixelSize: theme.fontHeading
                                    font.weight: Font.DemiBold
                                }
                                Text {
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    text: "Donanımınız ve KDE Plasma Wayland ortamınız salt okunur olarak algılandı. Mevcut ayarlarınız ve kişisel verileriniz değiştirilmez."
                                    color: theme.textSecondary
                                    font.pixelSize: theme.fontSmall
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
                            columnSpacing: theme.spaceSmall + 2
                            rowSpacing: theme.spaceSmall
                            Repeater {
                                model: wizard.wiz ? wizard.wiz.hardwareCards : []
                                delegate: Rectangle {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    implicitHeight: hwRow.implicitHeight + 16
                                    radius: theme.radiusControl + 2
                                    color: theme.surface
                                    border.width: 1
                                    border.color: modelData.ok ? theme.borderSubtle : theme.warning
                                    RowLayout {
                                        id: hwRow
                                        anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 10 }
                                        spacing: 10
                                        Rectangle {
                                            Layout.preferredWidth: 30; Layout.preferredHeight: 30
                                            radius: theme.radiusControl - 1
                                            color: theme.background
                                            border.width: 1
                                            border.color: modelData.ok ? theme.accentBorder : theme.warning
                                            LineIcon {
                                                anchors.centerIn: parent
                                                width: 15; height: 15
                                                kind: modelData.icon || "chip"
                                                ink: modelData.ok ? theme.accent : theme.warning
                                            }
                                        }
                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            spacing: 1
                                            RowLayout {
                                                Layout.fillWidth: true
                                                Text {
                                                    Layout.fillWidth: true
                                                    text: modelData.label
                                                    color: theme.muted
                                                    font.pixelSize: 12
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
                                                font.pixelSize: theme.fontSmall
                                                font.weight: Font.DemiBold
                                                elide: Text.ElideRight
                                            }
                                            Text {
                                                Layout.fillWidth: true
                                                text: modelData.detail
                                                textFormat: Text.PlainText
                                                wrapMode: Text.WordWrap
                                                color: theme.textSecondary
                                                font.pixelSize: 12
                                            }
                                        }
                                    }
                                }
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: secNoteCol.implicitHeight + 18
                            radius: theme.radius
                            color: theme.background
                            border.width: 1
                            border.color: theme.borderSubtle
                            ColumnLayout {
                                id: secNoteCol
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 11 }
                                spacing: 4
                                Text {
                                    text: "Güvenlik ve veri koruma ilkeleri"
                                    color: theme.accentSoft
                                    font.pixelSize: theme.fontSmall
                                    font.weight: Font.DemiBold
                                }
                                Text {
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    color: theme.textSecondary
                                    font.pixelSize: theme.fontSmall
                                    lineHeight: 1.4
                                    text: "• API anahtarları ve parolalar yalnız KWallet güvenli deposunda saklanır.\n"
                                        + "• Yaver yönetici (sudo) parolası istemez; sistem paketleri ve kök işlemleri gerektiğinde KDE Polkit penceresinde onayınıza sunulur.\n"
                                        + "• İstediğiniz adımda 'Sonra devam et' diyerek çıkabilir, bir sonraki açılışta kaldığınız adımdan devam edebilirsiniz."
                                }
                            }
                        }

                        // Optional components can be installed later (path depends on source vs wheel install)
                        Text {
                            objectName: "wizardLaterInstallHint"
                            visible: wizard.laterHint.length > 0
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            textFormat: Text.PlainText
                            color: theme.muted
                            font.pixelSize: 12
                            text: wizard.laterHint
                        }
                    }
                }

                // =============================================================
                // STEP 2 — SAĞLAYICI SEÇİMİ (Abonelik / API / ücretsiz)
                // =============================================================
                UiScrollView {
                    id: step2Scroll
                    clip: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: Math.max(240, step2Scroll.availableWidth - 6)
                        spacing: theme.gap

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 4
                            Text { text: "Yapay zekâ sağlayıcısını seçin"; color: wizPalette.textPrimary; font.pixelSize: theme.fontTitle; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                            Text {
                                Layout.fillWidth: true; wrapMode: Text.WordWrap
                                color: wizPalette.textSecondary; font.pixelSize: theme.fontSmall; lineHeight: 1.35
                                text: "Yaver'in yapay zekâ özelliklerini kullanabilmesi için en az bir desteklenen yapay zekâ hesabı bağlantısı gereklidir (Codex, Antigravity agy, OpenRouter ücretsiz veya OpenAI API). Abonelik: ChatGPT veya Google hesabınızın aylık planıyla çalışır, istek başına ücret yoktur. API: her istek ayrıca ücretlendirilir (OpenRouter'da yalnız ücretsiz modeller kullanılır). Ücretli API anahtarı zorunlu değildir; seçiminizi daha sonra Ayarlar'dan değiştirebilirsiniz."
                            }
                        }

                        Repeater {
                            model: ["codex", "antigravity_acp"]
                            delegate: ProviderCliCard {
                                required property string modelData
                                provider: modelData; app: wizard.appBackend; setup: wizard.wiz; prefix: "wizard"
                            }
                        }

                        DetailsSection {
                            objectName: "wizardAdvancedProviders"
                            title: "Gelişmiş seçenekler · API anahtarları"
                            Layout.fillWidth: true
                            expanded: Boolean(wizard.appBackend && wizard.appBackend.chatProvider === "openai_api")
                        Repeater {
                            model: wizard.wiz ? wizard.wiz.providerGuides.filter(g => g.id !== "codex" && g.id !== "antigravity_acp") : []
                            delegate: Rectangle {
                                required property var modelData
                                readonly property bool chosen: wizard.providerSelected(modelData)
                                objectName: "wizardProviderGuide_" + modelData.id
                                Layout.fillWidth: true
                                implicitHeight: gCol.implicitHeight + 16
                                radius: 12
                                color: chosen ? theme.selectedBg : theme.surface
                                border.color: chosen ? theme.accent : theme.borderSubtle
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
                                                font.pixelSize: 12; font.weight: Font.Medium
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
                                            color: theme.muted; font.pixelSize: 12
                                        }
                                    }
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        Text {
                                            Layout.fillWidth: true
                                            visible: Boolean(modelData.availability)
                                            text: modelData.availability || ""
                                            textFormat: Text.PlainText
                                            color: modelData.available ? theme.muted : theme.warning
                                            font.pixelSize: 12
                                            elide: Text.ElideRight
                                        }
                                        Item { Layout.fillWidth: !Boolean(modelData.availability) }
                                        ActionButton {
                                            visible: Boolean(modelData.url)
                                            text: "Resmî sayfa ↗"
                                            compact: true
                                            quiet: true
                                            onClicked: if (wizard.appBackend) wizard.appBackend.openSource(modelData.url)
                                        }
                                        ActionButton {
                                            objectName: "wizardSelectProvider_" + modelData.id
                                            visible: Boolean(modelData.providerId)
                                            text: chosen ? "Seçildi" : "Bunu kullan"
                                            compact: true
                                            primary: chosen
                                            enabled: !chosen && Boolean(wizard.appBackend && !wizard.appBackend.busy)
                                            onClicked: wizard.selectProvider(modelData)
                                        }
                                    }
                                }
                            }
                        }
                        }

                        Text {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap
                            color: theme.muted; font.pixelSize: 12
                            text: "Bilgisayarda çalışan yerel model sağlayıcısı henüz desteklenmiyor; yukarıdaki seçeneklerden biriyle başlayabilirsiniz."
                        }
                    }
                }

                // =============================================================
                // STEP 3 — HESAP BAĞLANTISI VE GERÇEK BAĞLANTI TESTİ
                // =============================================================
                UiScrollView {
                    id: step3ConnScroll
                    clip: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: Math.max(240, step3ConnScroll.availableWidth - 6)
                        spacing: theme.gap

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 4
                            Text { text: "Hesabı bağlayın ve bağlantıyı test edin"; color: wizPalette.textPrimary; font.pixelSize: theme.fontTitle; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                            Text {
                                Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                color: wizPalette.textSecondary; font.pixelSize: theme.fontSmall
                                text: "Seçili sağlayıcı: " + (wizard.connSummary.provider || "yok") + " · Durum: " + (wizard.appBackend ? wizard.appBackend.status : "")
                            }
                        }

                        // Requirement notice: >= 1 supported AI account connection required
                        Rectangle {
                            objectName: "wizardAccountRequirementBanner"
                            visible: !wizard.connSummary.verified
                            Layout.fillWidth: true
                            implicitHeight: reqAccCol.implicitHeight + 16
                            radius: 10
                            color: wizPalette.cardBg
                            border.width: 1
                            border.color: wizPalette.warning
                            RowLayout {
                                id: reqAccCol
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 10 }
                                spacing: 10
                                LineIcon { Layout.preferredWidth: 16; Layout.preferredHeight: 16; kind: "alert"; ink: wizPalette.warning }
                                Text {
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    color: wizPalette.textSecondary
                                    font.pixelSize: 12
                                    lineHeight: 1.35
                                    text: "En az bir desteklenen yapay zekâ hesabı bağlantısı gereklidir (Codex, agy, OpenRouter ücretsiz veya OpenAI API) ve gerçek bağlantı testi ile doğrulanmalıdır. Şimdi bağlanmak istemiyorsanız 'Sonra devam et' düğmesiyle ilerlemenizi kaydedebilirsiniz."
                                }
                            }
                        }

                        // Honest connection result: success only after a real test
                        Rectangle {
                            objectName: "wizardConnectionSummary"
                            Layout.fillWidth: true
                            implicitHeight: connSumCol.implicitHeight + 16
                            radius: 12
                            color: wizPalette.cardBgAlt
                            border.color: wizard.connSummary.verified ? wizard.toneColor(wizard.connSummary.tone) : wizPalette.cardBorder
                            ColumnLayout {
                                id: connSumCol
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 10 }
                                spacing: 3
                                Text {
                                    objectName: "wizardConnectionSummaryTitle"
                                    text: wizard.connSummary.title || ""
                                    textFormat: Text.PlainText
                                    color: wizard.toneColor(wizard.connSummary.tone)
                                    font.pixelSize: 13; font.weight: Font.DemiBold
                                }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    text: wizard.connSummary.detail || ""
                                    color: theme.muted; font.pixelSize: 12
                                }
                            }
                        }

                        // Subscription sign-in: starts only when the user presses the card's button
                        Repeater {
                            model: ["codex", "antigravity_acp"]
                            delegate: ProviderCliCard {
                                required property string modelData
                                visible: current || Boolean(wizard.appBackend && wizard.appBackend.chatProvider === "openai_api")
                                provider: modelData; app: wizard.appBackend; setup: wizard.wiz; prefix: "wizardLink"
                            }
                        }
                        Text {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap
                            color: theme.muted; font.pixelSize: 12
                            text: "Giriş sağlayıcının kendi sayfasında yapılır; Yaver parolanızı görmez. Bu adımı atlayıp daha sonra Ayarlar → Hesaplar ve Abonelikler bölümünden de bağlanabilirsiniz."
                        }

                        // API keys (OpenAI API or OpenRouter free) and optional search keys, stored only in KWallet
                        DetailsSection {
                            objectName: "wizardAdvancedKeys"
                            title: "Gelişmiş seçenekler · API anahtarları"
                            Layout.fillWidth: true
                            expanded: Boolean(wizard.appBackend && wizard.appBackend.chatProvider === "openai_api")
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
                                Text { text: "API anahtarı (isteğe bağlı · yalnız KWallet)"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                                    color: theme.muted; font.pixelSize: 12
                                    text: wizard.apiFree
                                        ? "OpenRouter seçili: yalnız ücretsiz (':free') modeller kullanılır."
                                        : ("OpenAI API kullanım başına ücretlendirilir (bütçe sınırı " + (wizard.appBackend ? wizard.appBackend.openaiBudgetDisplay : "") + "). Abonelikle bağlandıysanız bu alanı boş bırakın.")
                                }
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 8
                                    SettingInput {
                                        id: wizardOpenAiKey
                                        objectName: "wizardOpenAiKeyInput"
                                        Layout.fillWidth: true
                                        echoMode: TextInput.Password
                                        maximumLength: 512
                                        placeholderText: wizard.apiKeySaved
                                            ? "Anahtar KWallet'ta kayıtlı (değiştirmek için yenisini girin)"
                                            : (wizard.apiFree ? "OpenRouter anahtarı (sk-or-...)" : "OpenAI API anahtarı (sk-...) — isteğe bağlı, ücretli")
                                    }
                                    ActionButton {
                                        objectName: "wizardSaveOpenAiKeyBtn"
                                        compact: true
                                        text: "KWallet'a kaydet"
                                        enabled: Boolean(wizard.appBackend && wizard.appBackend.integrations && !wizard.appBackend.integrations.busy && wizardOpenAiKey.text.trim().length >= 8)
                                        onClicked: {
                                            wizard.appBackend.integrations.saveKey(wizard.apiFree ? "openrouter-free" : "openai-api", wizardOpenAiKey.text.trim())
                                            wizardOpenAiKey.text = ""
                                        }
                                    }
                                    ActionButton {
                                        objectName: "wizardConnectApiBtn"
                                        compact: true
                                        primary: true
                                        text: "Bağlan ve doğrula"
                                        enabled: Boolean(wizard.appBackend && wizard.appBackend.chatProvider === "openai_api" && wizard.apiKeySaved
                                            && !wizard.appBackend.busy && !(wizard.appBackend.integrations && wizard.appBackend.integrations.busy))
                                        onClicked: if (wizard.appBackend) wizard.appBackend.connectOpenAiApi()
                                    }
                                }
                                Text {
                                    visible: Boolean(wizard.appBackend && wizard.appBackend.integrations && wizard.appBackend.integrations.status.length > 0)
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    color: theme.accentSoft; font.pixelSize: 12
                                    text: (wizard.appBackend && wizard.appBackend.integrations) ? wizard.appBackend.integrations.status : ""
                                }
                            }
                        }
                    }
                }

                // =============================================================
                // STEP 4 — ARAMA SAĞLAYICILARI (İsteğe bağlı)
                // =============================================================
                UiScrollView {
                    id: searchStepScroll
                    clip: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: Math.max(240, searchStepScroll.availableWidth - 6)
                        spacing: theme.gap
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 4
                            Text { text: "İnternet araması"; color: theme.text; font.pixelSize: theme.fontTitle; font.weight: Font.DemiBold }
                            Text {
                                Layout.fillWidth: true; wrapMode: Text.WordWrap
                                color: theme.textSecondary; font.pixelSize: theme.fontSmall
                                text: "Arama anahtarsız da çalışır. Daha geniş kapsam isterseniz aşağıdakilerden birini ekleyin; biri yeterlidir. Sorgularınız kullandığınız sağlayıcıya gider."
                            }
                        }
                        Repeater {
                            model: wizard.wiz ? wizard.wiz.searchGuides : []
                            delegate: Rectangle {
                                required property var modelData
                                readonly property bool ready: modelData.service === "" || wizard.searchKeySaved(modelData.id)
                                objectName: "wizardSearchGuide_" + modelData.id
                                Layout.fillWidth: true
                                implicitHeight: searchGuideCol.implicitHeight + 16
                                radius: 10
                                color: theme.surface
                                border.color: ready ? theme.accentBorder : theme.borderSubtle
                                ColumnLayout {
                                    id: searchGuideCol
                                    anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 10 }
                                    spacing: 2
                                    RowLayout {
                                        Layout.fillWidth: true
                                        Text { Layout.fillWidth: true; text: modelData.label; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold }
                                        Text {
                                            text: modelData.service === "" ? "Hazır" : (ready ? "Anahtar kayıtlı" : "Anahtar eklenmedi")
                                            color: ready ? theme.success : theme.muted; font.pixelSize: 12
                                        }
                                    }
                                    Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: modelData.purpose; color: theme.textSecondary; font.pixelSize: 12 }
                                    Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: "Kota: " + modelData.quota + " · Ücret: " + modelData.cost; color: theme.muted; font.pixelSize: 12 }
                                    Text { visible: modelData.service !== ""; Layout.fillWidth: true; wrapMode: Text.WordWrap; text: "Eklenmezse: " + modelData.without; color: theme.muted; font.pixelSize: 12 }
                                }
                            }
                        }
                        Text {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap
                            color: theme.subtle; font.pixelSize: 12
                            text: "Kota ve ücretler " + (wizard.wiz ? wizard.wiz.searchPriceDate : "") + " tarihlidir; kaydolmadan önce sağlayıcının sayfasından doğrulayın."
                        }
                        Rectangle {
                            objectName: "wizardSearchKeyCard"
                            Layout.fillWidth: true
                            implicitHeight: searchKeyCol.implicitHeight + 18
                            radius: 12
                            color: theme.background
                            border.color: theme.border
                            ColumnLayout {
                                id: searchKeyCol
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 11 }
                                spacing: 8
                                Text { text: "Arama anahtarı ekle (yalnız KWallet)"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold }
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
                                    color: theme.accentSoft; font.pixelSize: 12
                                    text: (wizard.appBackend && wizard.appBackend.integrations) ? wizard.appBackend.integrations.status : ""
                                }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                                    color: theme.muted; font.pixelSize: 12
                                    text: "Anahtarı kaydetmek arama yapmaz ve kota harcamaz. Denemek veya sıralamak için: Ayarlar → İnternet."
                                }
                            }
                        }
                        }
                    }
                }

                // =============================================================
                // STEP 5 — SES (İsteğe bağlı: ses motoru, mikrofon, hoparlör, uyandırma kelimesi)
                // =============================================================
                UiScrollView {
                    id: step3Scroll
                    clip: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: Math.max(240, step3Scroll.availableWidth - 6)
                        spacing: theme.gap

                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 4
                            Text { text: "Sesli iletişim (isteğe bağlı)"; color: theme.text; font.pixelSize: theme.fontTitle; font.weight: Font.DemiBold }
                            Text {
                                Layout.fillWidth: true; wrapMode: Text.WordWrap
                                text: "Yaver'le yazarak da konuşabilirsiniz; ses kapalı kalabilir. Varsayılan konuşma tanıma ve Türkçe ses sentezi ücretsizdir ve cihaz içinde çalışır. Sihirbaz mikrofonu kendiliğinden açmaz."
                                color: theme.textSecondary; font.pixelSize: theme.fontSmall
                            }
                            Text {
                                objectName: "wizardVoiceLaterHint"
                                visible: wizard.laterHint.length > 0
                                Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                text: wizard.laterHint
                                color: theme.muted; font.pixelSize: 12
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
                                        Text { text: "Giriş mikrofonu"; color: theme.muted; font.pixelSize: 12 }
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
                                        Text { text: "Çıkış hoparlörü / kulaklık"; color: theme.muted; font.pixelSize: 12 }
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
                                    color: theme.muted; font.pixelSize: 12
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
                                    font.pixelSize: 12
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
                                    color: theme.muted; font.pixelSize: 12
                                    text: (wizard.appBackend && wizard.appBackend.voice && wizard.appBackend.voice.wakeWordStatus)
                                        ? wizard.appBackend.voice.wakeWordStatus
                                        : "Varsayılan olarak kapalıdır; açtığınızda tüm dinleme yalnızca cihaz içinde gerçekleşir."
                                }
                            }
                        }
                    }
                }

                // =============================================================
                // STEP 6 — EKRAN PAYLAŞIMI VE BİLGİSAYAR KONTROLÜ (İsteğe bağlı)
                // =============================================================
                UiScrollView {
                    id: step5ScreenScroll
                    clip: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: Math.max(240, step5ScreenScroll.availableWidth - 6)
                        spacing: theme.gap

                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 4
                            Text { text: "Ekran paylaşımı ve bilgisayar kontrolü (isteğe bağlı)"; color: theme.text; font.pixelSize: theme.fontTitle; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                            Text {
                                Layout.fillWidth: true; wrapMode: Text.WordWrap
                                text: "Bu özellikleri kullanmak zorunda değilsiniz. Ekran paylaşımı ve fare/klavye denetimi yalnız sizin KDE penceresinde vereceğiniz izinle açılır; sihirbaz bu izni kendiliğinden istemez."
                                color: theme.textSecondary; font.pixelSize: theme.fontSmall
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
                                    text: "KDE ekran izniyle ekran paylaşımını kullanmaya izin ver"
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
                                    color: theme.muted; font.pixelSize: 12; lineHeight: 1.4
                                    text: "Fiziksel fare/klavye denetimi yalnızca Tam Yetki modunda ve KDE 'Uzaktan Denetim' penceresinde vereceğiniz fiziksel onayla açılır. /dev/uinput atlatması kapalıdır; parola ve Polkit pencerelerinde girdi otomatik engellenir."
                                }
                                Text {
                                    objectName: "wizardPortalStatusText"
                                    visible: text.length > 0
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    color: (wizard.appBackend && wizard.appBackend.agent && wizard.appBackend.agent.portalInputActive) ? theme.success : theme.accentSoft
                                    font.pixelSize: 12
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
                                Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; Layout.topMargin: 4; Layout.bottomMargin: 4 }
                                UiSwitch {
                                    objectName: "wizardDesktopEngineSwitch"
                                    text: "Masaüstü kontrolü"
                                    checked: Boolean(wizard.appBackend && wizard.appBackend.desktopEnginePermissionEnabled)
                                    onToggled: if (wizard.appBackend) wizard.appBackend.setDesktopEnginePermission(checked)
                                }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                                    color: theme.muted; font.pixelSize: 12; lineHeight: 1.4
                                    text: "Bu kalıcı bir KWin iznidir (.desktop kaydı); kendiliğinden kurulmaz. Kapattığında kayıt silinir. Motor ilk kullanımda arka planda derlenir; uçbirim gerekmez."
                                }
                                Text {
                                    objectName: "wizardDesktopEngineBuildText"
                                    visible: Boolean(wizard.appBackend && wizard.appBackend.desktopEngineBuildMessage && wizard.appBackend.desktopEngineBuildMessage.length > 0)
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    color: (wizard.appBackend && wizard.appBackend.desktopEngineBuildState === "ready") ? theme.success : theme.warning
                                    font.pixelSize: 12
                                    text: wizard.appBackend ? wizard.appBackend.desktopEngineBuildMessage : ""
                                }
                                ActionButton {
                                    objectName: "wizardInstallCargoBtn"
                                    visible: Boolean(wizard.appBackend && wizard.appBackend.desktopEngineBuildState === "cargo_missing")
                                    text: "cargo kur"
                                    compact: true
                                    onClicked: if (wizard.appBackend) wizard.appBackend.suggestInstallCargo()
                                }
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
                                        color: theme.accentSoft; font.pixelSize: 12; font.weight: Font.DemiBold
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

                    }
                }

                // =============================================================
                // STEP 7 — MUHAFIZ (Güvenlik tercihleri)
                // =============================================================
                UiScrollView {
                    id: step6GuardScroll
                    clip: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: Math.max(240, step6GuardScroll.availableWidth - 6)
                        spacing: theme.gap

                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 4
                            Text { text: "Muhafız güvenlik tercihleri"; color: theme.text; font.pixelSize: theme.fontTitle; font.weight: Font.DemiBold }
                            Text {
                                Layout.fillWidth: true; wrapMode: Text.WordWrap
                                text: "Muhafız sistem sağlığını ve güvenliği yerel olarak izler. Polkit gerektiren kök yardımcıları burada otomatik kurulmaz."
                                color: theme.textSecondary; font.pixelSize: theme.fontSmall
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
                                    color: theme.muted; font.pixelSize: 12
                                    text: "Not: Çekirdek erişim izleyici ve kök yardımcıları isteğe bağlıdır ve Polkit onayı gerektirir; bilgisayar başındayken Ayarlar → Gizlilik ve Güvenlik üzerinden kurulabilir."
                                }
                            }
                        }

                    }
                }

                // =============================================================
                // STEP 8 — ÖZET VE BAŞLATMA (Seçimlerin özeti + gerçek çalışma doğrulaması)
                // =============================================================
                UiScrollView {
                    id: step5Scroll
                    clip: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: Math.max(240, step5Scroll.availableWidth - 6)
                        spacing: theme.gap

                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 4
                            Text {
                                text: "Özet"
                                color: theme.text
                                font.pixelSize: theme.fontTitle
                                font.weight: Font.DemiBold
                            }
                            Text {
                                Layout.fillWidth: true
                                wrapMode: Text.WordWrap
                                color: theme.textSecondary
                                font.pixelSize: theme.fontSmall
                                text: "Eksik kalan bir adım varsa yanındaki düğmeyle doğrudan o adıma dönebilirsiniz. Yaver'i başlattıktan sonra da bütün ayarlar değiştirilebilir."
                            }
                        }

                        Rectangle {
                            objectName: "wizardFinalSummary"
                            Layout.fillWidth: true
                            implicitHeight: finalCol.implicitHeight + 20
                            radius: theme.radius
                            color: wizPalette.cardBg
                            border.width: 1
                            border.color: wizard.connSummary.verified ? wizPalette.accentBlue : wizPalette.warning
                            ColumnLayout {
                                id: finalCol
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 12 }
                                spacing: 6
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: theme.spaceSmall
                                    LineIcon {
                                        Layout.preferredWidth: 16; Layout.preferredHeight: 16
                                        kind: wizard.connSummary.verified ? "check" : "alert"
                                        ink: wizard.connSummary.verified ? wizard.toneColor(wizard.connSummary.tone) : wizPalette.warning
                                    }
                                    Text {
                                        objectName: "wizardFinalConnectionText"
                                        Layout.fillWidth: true
                                        wrapMode: Text.WordWrap
                                        textFormat: Text.PlainText
                                        color: wizard.connSummary.verified ? wizard.toneColor(wizard.connSummary.tone) : wizPalette.warning
                                        font.pixelSize: theme.fontSmall
                                        font.weight: Font.DemiBold
                                        text: "Yapay zekâ: " + (wizard.connSummary.provider ? (wizard.connSummary.provider + " · ") : "") + (wizard.connSummary.title || "")
                                            + (wizard.connSummary.verified ? "" : " — bağlantı doğrulanmadı; en az bir desteklenen yapay zekâ hesabı gereklidir. 'Bağlan' ile şimdi ekleyebilir, 'Sonra devam et' ile kaydedip çıkabilir veya Ayarlar → Hesaplar ve Abonelikler bölümünden bağlanabilirsiniz.")
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    textFormat: Text.PlainText
                                    color: wizPalette.textSecondary
                                    font.pixelSize: 12
                                    lineHeight: 1.4
                                    text: "Kurulum profili: " + (wizard.selectedProfile === "minimal" ? "Minimal Kurulum" : "Önerilen Kurulum")
                                        + " · Bileşenler: " + wizard.readyChecksCount + "/" + wizard.allChecks.length + " hazır"
                                        + (wizard.missingChecksCount > 0 ? (" (" + wizard.missingChecksCount + " eksik)") : "")
                                        + " · Çalışma modu: " + (wizard.appBackend ? wizard.appBackend.mode : "Sadece Öneri")
                                }
                            }
                        }

                        // Optional personalization: Hitap tercihi (addressName)
                        Rectangle {
                            objectName: "wizardAddressNameCard"
                            Layout.fillWidth: true
                            implicitHeight: addrCol.implicitHeight + 20
                            radius: 12
                            color: wizPalette.cardBg
                            border.width: 1
                            border.color: wizPalette.cardBorder
                            ColumnLayout {
                                id: addrCol
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 12 }
                                spacing: 6
                                Text {
                                    text: "Hitap tercihi (isteğe bağlı)"
                                    color: wizPalette.textPrimary
                                    font.pixelSize: 13
                                    font.weight: Font.DemiBold
                                }
                                Text {
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    color: wizPalette.textSecondary
                                    font.pixelSize: 12
                                    text: "Yaver'in size nasıl hitap etmesini istersiniz? İsteğe bağlıdır, boş bırakabilirsiniz."
                                }
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    SettingInput {
                                        id: wizardAddressNameInput
                                        objectName: "wizardAddressNameInput"
                                        Layout.fillWidth: true
                                        maximumLength: 60
                                        text: wizard.appBackend ? wizard.appBackend.addressName : ""
                                        placeholderText: "Örn. Enes (boş bırakılabilir)"
                                        onAccepted: if (wizard.appBackend) wizard.appBackend.setAddressName(text)
                                        onActiveFocusChanged: if (!activeFocus && wizard.appBackend) wizard.appBackend.setAddressName(text)
                                    }
                                    ActionButton {
                                        objectName: "wizardSaveAddressNameBtn"
                                        compact: true
                                        text: "Kaydet"
                                        enabled: Boolean(wizard.appBackend)
                                        onClicked: if (wizard.appBackend) wizard.appBackend.setAddressName(wizardAddressNameInput.text)
                                    }
                                }
                            }
                        }

                        // Interactive step readiness checklist: shares wizard.stepStatus() with the stepper bar.
                        GridLayout {
                            Layout.fillWidth: true
                            columns: width >= 540 ? 2 : 1
                            columnSpacing: theme.spaceSmall + 2
                            rowSpacing: theme.spaceSmall
                            Repeater {
                                model: wizard.summarySteps
                                delegate: Rectangle {
                                    required property int modelData
                                    readonly property int stepIdx: modelData
                                    readonly property var st: wizard.stepStatus(stepIdx)
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    implicitHeight: sumRow.implicitHeight + 18
                                    radius: theme.radiusControl + 2
                                    color: theme.surface
                                    border.width: 1
                                    border.color: st.tone === "warning" ? theme.warning : theme.borderSubtle
                                    RowLayout {
                                        id: sumRow
                                        anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 10 }
                                        spacing: theme.spaceSmall
                                        LineIcon {
                                            Layout.preferredWidth: 16; Layout.preferredHeight: 16
                                            kind: st.tone === "success" ? "check" : (st.tone === "warning" ? "alert" : "info")
                                            ink: st.tone === "success" ? theme.success : (st.tone === "warning" ? theme.warning : theme.muted)
                                        }
                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            spacing: 2
                                            Text {
                                                Layout.fillWidth: true
                                                text: st.title
                                                color: theme.text
                                                font.pixelSize: theme.fontSmall
                                                font.weight: Font.DemiBold
                                                elide: Text.ElideRight
                                            }
                                            Text {
                                                Layout.fillWidth: true
                                                text: st.detail
                                                textFormat: Text.PlainText
                                                wrapMode: Text.WordWrap
                                                color: st.tone === "warning" ? theme.warning : theme.textSecondary
                                                font.pixelSize: 12
                                            }
                                        }
                                        ActionButton {
                                            text: st.action
                                            compact: true
                                            quiet: st.tone !== "warning"
                                            primary: st.tone === "warning"
                                            enabled: !(wizard.wiz && wizard.wiz.installBusy)
                                            onClicked: wizard.goToStep(stepIdx)
                                        }
                                    }
                                }
                            }
                        }

                        Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle }

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: theme.spaceMedium
                            ColumnLayout {
                                Layout.fillWidth: true; spacing: 2
                                Text { text: "Yerel çalışma doğrulaması"; color: theme.text; font.pixelSize: theme.fontBody; font.weight: Font.DemiBold }
                                Text {
                                    objectName: "wizardVerifySummaryText"
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    color: theme.textSecondary; font.pixelSize: theme.fontSmall
                                    text: (wizard.wiz && wizard.wiz.verifyBusy)
                                        ? "Gerçek sistem, SQLite, yalıtım, Muhafız ve ses denetimleri çalışıyor…"
                                        : (wizard.verifyResult.summary || "Kurulumu tamamlamadan önce gerçek yerel bileşenleri test edin.")
                                }
                            }
                            ActionButton {
                                objectName: "wizardRunVerifyBtn"
                                text: (wizard.wiz && wizard.wiz.verifyBusy) ? "Doğrulanıyor…" : "Tekrar doğrula"
                                glyph: "refresh"
                                primary: true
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
                                                    font.pixelSize: 12; font.weight: Font.Medium
                                                }
                                            }
                                            Text {
                                                visible: modelData.durationMs > 0
                                                text: modelData.durationMs + " ms"
                                                color: theme.subtle; font.pixelSize: 12
                                            }
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: modelData.detail
                                            textFormat: Text.PlainText
                                            wrapMode: Text.WordWrap
                                            color: theme.muted; font.pixelSize: 12
                                        }
                                    }
                                }
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: doneNote.implicitHeight + 16
                            radius: 10
                            color: wizPalette.cardBgAlt
                            border.color: wizPalette.cardBorder
                            Text {
                                id: doneNote
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 10 }
                                wrapMode: Text.WordWrap
                                color: wizPalette.textSecondary; font.pixelSize: 12
                                text: "'Yaver'i başlat' ile sihirbaz kapanır ve sohbet ekranı açılır. Sihirbazı dilediğiniz zaman Ayarlar → Genel → Kurulum sihirbazını aç üzerinden yeniden çalıştırabilirsiniz."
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

    // Inline License & Release Notes viewer (stays scoped inside SetupWizard; no external browser required)
    Dialog {
        id: wizInfoDialog
        objectName: "wizardInfoDialog"
        parent: wizard.contentItem
        anchors.centerIn: parent
        width: Math.min(640, wizard.width - 48)
        height: Math.min(480, wizard.height - 80)
        modal: true
        padding: 18
        title: wizard.infoModalMode === "license" ? "Lisans Bilgileri (GPL-3.0-or-later)" : ("Sürüm Notları · Yaver v" + wizard.wizardVersion)
        background: Rectangle {
            radius: 14
            color: wizPalette.sidebarBg
            border.width: 1
            border.color: wizPalette.cardBorder
        }
        header: RowLayout {
            spacing: 10
            Text {
                Layout.fillWidth: true
                Layout.leftMargin: 18
                Layout.topMargin: 14
                text: wizInfoDialog.title
                color: wizPalette.textPrimary
                font.pixelSize: 15
                font.weight: Font.DemiBold
                elide: Text.ElideRight
            }
            ActionButton {
                Layout.rightMargin: 14
                Layout.topMargin: 12
                text: "Kapat"
                compact: true
                quiet: true
                onClicked: wizInfoDialog.close()
            }
        }
        contentItem: ScrollView {
            clip: true
            contentWidth: availableWidth
            Text {
                objectName: "wizardInfoDialogBody"
                width: wizInfoDialog.availableWidth - 16
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                color: wizPalette.textSecondary
                font.pixelSize: 12
                lineHeight: 1.45
                text: wizard.infoModalMode === "license"
                    ? (wizard.wiz ? wizard.wiz.licenseSummary : ((wizard.appBackend && wizard.appBackend.about) ? wizard.appBackend.about.privacySummary : "GPL-3.0-or-later"))
                    : (wizard.wiz ? wizard.wiz.releaseNotesSummary : ((wizard.appBackend && wizard.appBackend.appUpdates && wizard.appBackend.appUpdates.releaseNotes) ? wizard.appBackend.appUpdates.releaseNotes : "Yaver Linux v" + wizard.wizardVersion))
            }
        }
        footer: RowLayout {
            Layout.fillWidth: true
            Item { Layout.fillWidth: true }
            ActionButton {
                Layout.rightMargin: 16
                Layout.bottomMargin: 12
                text: "Tamam"
                compact: true
                accentFill: true
                onClicked: wizInfoDialog.close()
            }
        }
    }

    footer: Rectangle {
        implicitHeight: footerRow.implicitHeight + 20
        color: wizPalette.headerBg
        Rectangle {
            anchors { left: parent.left; right: parent.right; top: parent.top }
            height: 1
            color: wizPalette.sidebarBorder
        }
        RowLayout {
            id: footerRow
            anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: 20; rightMargin: 20 }
            spacing: theme.spaceSmall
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
            Item { Layout.fillWidth: true }
            ActionButton {
                objectName: "wizardBack"
                text: "Geri"
                enabled: wizard.step > 0 && !(wizard.wiz && wizard.wiz.installBusy)
                onClicked: wizard.goToStep(wizard.step - 1)
            }
            ActionButton {
                id: wizardNextBtn
                objectName: "wizardNext"
                accentFill: true
                enabled: !(wizard.wiz && wizard.wiz.installBusy)
                text: wizard.step === wizard.steps.length - 1 ? "Yaver'i başlat" : "İleri"
                contentItem: Text {
                    text: wizardNextBtn.text
                    textFormat: Text.PlainText
                    color: "#FFFFFF"
                    font.pixelSize: 13
                    font.weight: Font.DemiBold
                    horizontalAlignment: Text.AlignHCenter
                    verticalAlignment: Text.AlignVCenter
                }
                background: Rectangle {
                    radius: theme.radiusControl
                    gradient: Gradient {
                        GradientStop { position: 0.0; color: !wizardNextBtn.enabled ? "#1E3A6E" : (wizardNextBtn.hovered ? wizPalette.accentBlueHover : wizPalette.accentBlue) }
                        GradientStop { position: 1.0; color: !wizardNextBtn.enabled ? "#162B52" : (wizardNextBtn.down ? wizPalette.accentBluePressed : "#1D4ED8") }
                    }
                    border.width: wizardNextBtn.activeFocus ? 1.5 : 1
                    border.color: wizardNextBtn.activeFocus ? "#FFFFFF" : "#3B82F6"
                }
                onClicked: {
                    if (wizard.step === wizard.steps.length - 1) {
                        if (wizard.appBackend && typeof wizardAddressNameInput !== "undefined"
                            && wizardAddressNameInput.text !== (wizard.appBackend.addressName || "")) {
                            wizard.appBackend.setAddressName(wizardAddressNameInput.text)
                        }
                        if (wizard.wiz) wizard.wiz.finish()
                        wizard.close()
                    } else {
                        var warnAi = (wizard.step === 3 && !wizard.connSummary.verified && wizard.wiz)
                        wizard.goToStep(wizard.step + 1)
                        if (warnAi) {
                            wizard.wiz.setNotice("En az bir desteklenen yapay zekâ hesabı bağlanıp doğrulanmalıdır (Codex, agy, OpenRouter ücretsiz veya OpenAI API). Şimdi bağlamak istemiyorsanız 'Sonra devam et' düğmesini kullanabilirsiniz.")
                        }
                    }
                }
            }
        }
    }
}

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

    readonly property var wiz: typeof setupWizard !== "undefined" ? setupWizard : null
    readonly property var appBackend: typeof backend !== "undefined" ? backend : null
    readonly property var steps: (wiz && wiz.stepTitles && wiz.stepTitles.length > 0)
        ? wiz.stepTitles
        : ["Hoş geldiniz", "Uyumluluk", "Sağlayıcı", "Bağlantı", "Arama", "Ses", "Ekran ve kontrol", "Muhafız", "Özet"]
    property int step: wiz ? wiz.currentStep : 0
    property string componentFilter: "all"
    property int selectedSearchKeyIdx: 0
    property var expandedComponents: ({})
    readonly property int contentMaxWidth: 960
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
    readonly property bool wideStepper: stepperRow.width >= 900

    readonly property int missingChecksCount: Math.max(0, allChecks.length - readyChecksCount)
    readonly property int missingRequiredCount: {
        var n = 0
        for (var i = 0; i < allChecks.length; i++) {
            if (allChecks[i].tier === "required" && !allChecks[i].ok) n++
        }
        return n
    }

    function toneColor(tone) {
        return tone === "success" ? theme.success : (tone === "warning" ? theme.warning : (tone === "danger" ? theme.danger : theme.textSecondary))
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

    contentItem: ColumnLayout {
        spacing: theme.spaceMedium

        // Centered, readable-width container so 1920+ screens stay comfortable and 760px fits cleanly.
        ColumnLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            Layout.maximumWidth: wizard.contentMaxWidth
            Layout.alignment: Qt.AlignHCenter
            spacing: theme.spaceMedium

        // 1. Stepper header: real progress bar + non-truncating step pills
        ColumnLayout {
            Layout.fillWidth: true
            spacing: theme.spaceSmall
            RowLayout {
                Layout.fillWidth: true
                spacing: theme.spaceSmall
                Text {
                    objectName: "wizardStepCounter"
                    text: "Adım " + (wizard.step + 1) + " / " + wizard.steps.length + " · " + wizard.steps[wizard.step]
                    color: theme.text
                    font.pixelSize: theme.fontBody
                    font.weight: Font.DemiBold
                }
                Rectangle {
                    visible: Boolean(wizard.wiz && wizard.wiz.resumed)
                    radius: theme.radiusControl
                    implicitHeight: 22
                    implicitWidth: resumeLbl.implicitWidth + 14
                    color: theme.selectedBg
                    border.width: 1
                    border.color: theme.accentBorder
                    Text {
                        id: resumeLbl
                        anchors.centerIn: parent
                        text: "Kaldığı yerden devam"
                        color: theme.accentSoft
                        font.pixelSize: 11
                        font.weight: Font.Medium
                    }
                }
                Item { Layout.fillWidth: true }
                Rectangle {
                    visible: wizard.allChecks.length > 0
                    radius: theme.radiusControl
                    implicitHeight: 22
                    implicitWidth: compChipLbl.implicitWidth + 14
                    color: wizard.missingRequiredCount > 0 ? theme.surface : theme.background
                    border.width: 1
                    border.color: wizard.missingRequiredCount > 0 ? theme.warning : theme.borderSubtle
                    Text {
                        id: compChipLbl
                        anchors.centerIn: parent
                        text: wizard.readyChecksCount + "/" + wizard.allChecks.length + " bileşen hazır"
                        color: wizard.missingRequiredCount > 0 ? theme.warning : theme.textSecondary
                        font.pixelSize: 11
                        font.weight: Font.Medium
                    }
                }
            }
            UiProgress {
                Layout.fillWidth: true
                from: 0
                to: Math.max(1, wizard.steps.length - 1)
                value: wizard.step
            }
            RowLayout {
                id: stepperRow
                Layout.fillWidth: true
                spacing: wizard.wideStepper ? 5 : 6
                Item {
                    visible: !wizard.wideStepper
                    Layout.fillWidth: true
                }
                Repeater {
                    model: wizard.steps
                    delegate: Rectangle {
                        id: stepPill
                        required property int index
                        required property string modelData
                        objectName: "wizardStepPill_" + index
                        readonly property bool active: index === wizard.step
                        readonly property bool visited: index < wizard.step
                        readonly property var st: wizard.stepStatus(index)
                        readonly property bool reallyDone: visited && st.tone === "success"
                        readonly property bool hasWarning: visited && st.tone === "warning"
                        readonly property bool showLabel: wizard.wideStepper || active
                        Layout.fillWidth: wizard.wideStepper
                        Layout.preferredWidth: pillContent.implicitWidth + (showLabel ? 16 : 18)
                        Layout.minimumWidth: showLabel ? (pillContent.implicitWidth + 10) : 30
                        height: 32
                        radius: theme.radiusControl
                        color: active ? theme.accent : (reallyDone ? theme.selectedBg : (visited ? theme.surface : theme.background))
                        border.width: stepPill.activeFocus ? 2 : 1
                        border.color: stepPill.activeFocus
                            ? (active ? theme.text : theme.accent)
                            : (active ? theme.accent : (reallyDone ? theme.accentBorder : (hasWarning ? theme.warning : (visited ? theme.border : theme.borderSubtle))))
                        activeFocusOnTab: !(wizard.wiz && wizard.wiz.installBusy)
                        Accessible.role: Accessible.Button
                        Accessible.name: (index + 1) + ". " + modelData + (active ? " (şu anki adım)" : (reallyDone ? " (tamam)" : (hasWarning ? " (eksik veya doğrulanmadı)" : (visited ? " (gezildi)" : ""))))
                        Keys.onReturnPressed: if (!(wizard.wiz && wizard.wiz.installBusy)) wizard.goToStep(index)
                        Keys.onSpacePressed: if (!(wizard.wiz && wizard.wiz.installBusy)) wizard.goToStep(index)
                        Loader {
                            anchors.fill: parent
                            active: !stepPill.showLabel && pillMouse.containsMouse
                            sourceComponent: UiTooltip { visible: true; text: (stepPill.index + 1) + ". " + stepPill.modelData }
                        }
                        Row {
                            id: pillContent
                            anchors.centerIn: parent
                            spacing: 4
                            LineIcon {
                                visible: !stepPill.active && stepPill.reallyDone
                                width: 11; height: 11
                                anchors.verticalCenter: parent.verticalCenter
                                kind: "check"
                                ink: theme.success
                            }
                            Text {
                                anchors.verticalCenter: parent.verticalCenter
                                text: stepPill.showLabel ? ((stepPill.index + 1) + ". " + stepPill.modelData) : String(stepPill.index + 1)
                                color: stepPill.active
                                    ? theme.accentTextOn
                                    : (stepPill.reallyDone ? theme.accentSoft : (stepPill.hasWarning ? theme.warning : (stepPill.visited ? theme.textSecondary : theme.muted)))
                                font.pixelSize: wizard.wideStepper ? 11 : theme.fontSmall
                                font.weight: stepPill.active ? Font.DemiBold : (stepPill.reallyDone ? Font.Medium : Font.Normal)
                            }
                        }
                        MouseArea {
                            id: pillMouse
                            anchors.fill: parent
                            hoverEnabled: true
                            cursorShape: Qt.PointingHandCursor
                            enabled: !(wizard.wiz && wizard.wiz.installBusy)
                            onClicked: wizard.goToStep(index)
                        }
                    }
                }
                Item {
                    visible: !wizard.wideStepper
                    Layout.fillWidth: true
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
            implicitHeight: fbRow.implicitHeight + 16
            radius: theme.radiusControl
            color: errMsg.length > 0 ? theme.dangerBg : theme.selectedBg
            border.width: 1
            border.color: errMsg.length > 0 ? theme.dangerBorder : theme.accentBorder
            RowLayout {
                id: fbRow
                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 10 }
                spacing: theme.spaceSmall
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
                    font.pixelSize: theme.fontSmall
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
            Layout.fillHeight: true
            Layout.minimumHeight: 200
            clip: true
            radius: theme.radiusCard
            color: theme.surfaceAlt

            StackLayout {
                anchors { fill: parent; margins: theme.tilePadding }
                currentIndex: wizard.step

                // =============================================================
                // STEP 0 — HOŞ GELDİNİZ (Kısa tanıtım)
                // =============================================================
                UiScrollView {
                    id: welcomeScroll
                    clip: true
                    contentWidth: availableWidth
                    ColumnLayout {
                        width: Math.max(240, welcomeScroll.availableWidth - 6)
                        spacing: theme.gap
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 4
                            Text {
                                objectName: "wizardWelcomeTitle"
                                text: "Yaver Linux'a hoş geldiniz"
                                color: theme.text
                                font.pixelSize: theme.fontTitle
                                font.weight: Font.DemiBold
                            }
                            Text {
                                Layout.fillWidth: true
                                wrapMode: Text.WordWrap
                                color: theme.textSecondary
                                font.pixelSize: theme.fontBody
                                lineHeight: 1.4
                                text: "Yaver, KDE Plasma masaüstünüz için Türkçe konuşan bir yapay zekâ yardımcısıdır: soru yanıtlar, internetten kaynaklı araştırma yapar, sistemi izler ve izin verdiğiniz ölçüde bilgisayarınızda iş yapar."
                            }
                        }

                        GridLayout {
                            Layout.fillWidth: true
                            columns: width >= 540 ? 2 : 1
                            columnSpacing: theme.spaceMedium
                            rowSpacing: theme.spaceMedium
                            Repeater {
                                model: [
                                    { icon: "layers", title: "Sistem ve bileşenler", text: "Donanım uyumluluğunu ve eksik bileşenleri tek ekranda görün; isterseniz tek tıkla kurun." },
                                    { icon: "globe", title: "Yapay zekâ ve arama", text: "Abonelik hesabınız, ücretsiz modeller veya API anahtarıyla başlayın. Ücretli anahtar zorunlu değildir." },
                                    { icon: "mic", title: "Ses ve ekran kontrolü", text: "Mikrofon, Türkçe sesli yanıt ve KDE izinli ekran paylaşımı tamamen isteğe bağlıdır." },
                                    { icon: "shield", title: "Muhafız ve gizlilik", text: "Anahtarlar yalnız KWallet'ta saklanır. Sistem ve kök izinleri her zaman onayınıza bağlıdır." }
                                ]
                                delegate: Rectangle {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    implicitHeight: wCardRow.implicitHeight + theme.tilePadding * 2 - 4
                                    radius: theme.radius
                                    color: theme.surface
                                    border.width: 1
                                    border.color: theme.borderSubtle
                                    RowLayout {
                                        id: wCardRow
                                        anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: theme.tilePadding - 2 }
                                        spacing: theme.spaceMedium
                                        Rectangle {
                                            Layout.preferredWidth: 34; Layout.preferredHeight: 34
                                            Layout.alignment: Qt.AlignTop
                                            radius: theme.radiusControl
                                            color: theme.background
                                            border.width: 1
                                            border.color: theme.accentBorder
                                            LineIcon {
                                                anchors.centerIn: parent
                                                width: 16; height: 16
                                                kind: modelData.icon
                                                ink: theme.accent
                                            }
                                        }
                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            spacing: 3
                                            Text {
                                                Layout.fillWidth: true
                                                text: modelData.title
                                                color: theme.text
                                                font.pixelSize: theme.fontBody
                                                font.weight: Font.DemiBold
                                                wrapMode: Text.WordWrap
                                            }
                                            Text {
                                                Layout.fillWidth: true
                                                wrapMode: Text.WordWrap
                                                color: theme.textSecondary
                                                font.pixelSize: theme.fontSmall
                                                lineHeight: 1.35
                                                text: modelData.text
                                            }
                                        }
                                    }
                                }
                            }
                        }

                        Rectangle {
                            Layout.fillWidth: true
                            implicitHeight: wStatusRow.implicitHeight + 22
                            radius: theme.radius
                            color: theme.background
                            border.width: 1
                            border.color: theme.borderSubtle
                            RowLayout {
                                id: wStatusRow
                                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; margins: 12 }
                                spacing: theme.spaceSmall
                                LineIcon {
                                    Layout.preferredWidth: 16; Layout.preferredHeight: 16
                                    kind: "info"
                                    ink: theme.accent
                                }
                                Text {
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    color: theme.textSecondary
                                    font.pixelSize: theme.fontSmall
                                    lineHeight: 1.35
                                    text: wizard.allChecks.length > 0
                                        ? ("İlk taramada " + wizard.readyChecksCount + "/" + wizard.allChecks.length + " bileşen hazır bulundu" + (wizard.missingChecksCount > 0 ? (", " + wizard.missingChecksCount + " bileşen eksik.") : "."))
                                        : "Kurulum adımlarını istediğiniz sırada geçebilir veya atlayabilirsiniz."
                                }
                                Text {
                                    visible: wizard.missingRequiredCount > 0
                                    text: wizard.missingRequiredCount + " zorunlu eksik"
                                    color: theme.warning
                                    font.pixelSize: theme.fontSmall
                                    font.weight: Font.DemiBold
                                }
                            }
                        }

                        Text {
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            color: theme.muted
                            font.pixelSize: theme.fontSmall
                            lineHeight: 1.35
                            text: "Hiçbir adım zorunlu değildir. 'Sonra devam et' ile çıkarsanız bir sonraki açılışta kaldığınız yerden devam edersiniz; sihirbazı dilediğiniz zaman Ayarlar → Genel → Kurulum sihirbazını aç ile yeniden açabilirsiniz."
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
                                    color: theme.text
                                    font.pixelSize: theme.fontTitle
                                    font.weight: Font.DemiBold
                                }
                                Rectangle {
                                    visible: wizard.allChecks.length > 0
                                    radius: theme.radiusControl
                                    implicitHeight: 24
                                    implicitWidth: missPillTxt.implicitWidth + 16
                                    color: wizard.missingChecksCount > 0 ? theme.surface : theme.selectedBg
                                    border.width: 1
                                    border.color: wizard.missingRequiredCount > 0 ? theme.warning : (wizard.missingChecksCount > 0 ? theme.border : theme.accentBorder)
                                    Text {
                                        id: missPillTxt
                                        anchors.centerIn: parent
                                        text: wizard.missingChecksCount > 0
                                            ? (wizard.missingChecksCount + " eksik · " + wizard.readyChecksCount + " hazır")
                                            : ("Tümü hazır (" + wizard.readyChecksCount + "/" + wizard.allChecks.length + ")")
                                        color: wizard.missingRequiredCount > 0 ? theme.warning : (wizard.missingChecksCount > 0 ? theme.textSecondary : theme.success)
                                        font.pixelSize: theme.fontSmall
                                        font.weight: Font.DemiBold
                                    }
                                }
                            }
                            Text {
                                Layout.fillWidth: true
                                wrapMode: Text.WordWrap
                                color: theme.textSecondary
                                font.pixelSize: theme.fontSmall
                                text: "Önce kurulum türünü seçin. Eksik bileşenleri tek tıkla kurabilir, ayrıntıları görmek için herhangi bir bileşen kartına tıklayabilirsiniz."
                            }
                        }

                        // Normal or minimal: the same two choices as ./kur.sh --normal and --minimal
                        GridLayout {
                            objectName: "wizardInstallProfiles"
                            Layout.fillWidth: true
                            columns: width < 600 ? 1 : 2
                            columnSpacing: theme.spaceMedium
                            rowSpacing: theme.spaceMedium
                            Repeater {
                                model: [
                                    { key: "normal", title: "Normal kurulum (önerilen)",
                                      text: "Ses tanıma, sesli yanıt ve modelleri, internet araştırması, ekran okuma, masaüstü kontrolü ve Muhafız hazırlanır. Eksik olanlar indirilir." },
                                    { key: "minimal", title: "Minimal kurulum",
                                      text: "Düşük donanım için yalnız çekirdek. Ağır bileşenler indirilmez; istediğinizde buradan eklersiniz." }
                                ]
                                delegate: Rectangle {
                                    id: profileCard
                                    required property var modelData
                                    readonly property bool chosen: Boolean(wizard.wiz && wizard.wiz.installProfile === modelData.key)
                                    readonly property bool complete: modelData.key === "normal" && wizard.missingRecommendedInstallableCount === 0
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    implicitHeight: profileCol.implicitHeight + theme.tilePadding * 2 - 4
                                    radius: theme.radius
                                    color: chosen ? theme.selectedBg : theme.surface
                                    border.width: chosen ? 1.5 : 1
                                    border.color: chosen ? theme.accent : theme.borderSubtle
                                    ColumnLayout {
                                        id: profileCol
                                        anchors { fill: parent; margins: theme.tilePadding - 2 }
                                        spacing: theme.spaceSmall
                                        RowLayout {
                                            Layout.fillWidth: true
                                            spacing: theme.spaceSmall
                                            Text {
                                                Layout.fillWidth: true
                                                wrapMode: Text.WordWrap
                                                text: profileCard.modelData.title
                                                color: theme.text
                                                font.pixelSize: theme.fontBody
                                                font.weight: Font.DemiBold
                                            }
                                            Rectangle {
                                                visible: profileCard.modelData.key === "normal" && !profileCard.complete
                                                radius: 6
                                                implicitHeight: 20
                                                implicitWidth: normMissTxt.implicitWidth + 10
                                                color: theme.background
                                                border.width: 1
                                                border.color: theme.accentBorder
                                                Text {
                                                    id: normMissTxt
                                                    anchors.centerIn: parent
                                                    text: wizard.missingRecommendedInstallableCount + " kurulabilir eksik"
                                                    color: theme.accentSoft
                                                    font.pixelSize: 10
                                                    font.weight: Font.Medium
                                                }
                                            }
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            wrapMode: Text.WordWrap
                                            text: profileCard.modelData.text
                                            color: theme.textSecondary
                                            font.pixelSize: theme.fontSmall
                                            lineHeight: 1.35
                                        }
                                        Item { Layout.fillHeight: true }
                                        ActionButton {
                                            objectName: "wizardProfile_" + profileCard.modelData.key
                                            text: profileCard.complete ? "Tüm standart bileşenler hazır"
                                                : profileCard.modelData.key === "normal"
                                                    ? ("Eksikleri kur (" + wizard.missingRecommendedInstallableCount + ")")
                                                    : profileCard.chosen ? "Seçildi" : "Böyle devam et"
                                            compact: true
                                            accentFill: profileCard.modelData.key === "normal" && !profileCard.complete
                                            quiet: profileCard.modelData.key === "minimal"
                                            enabled: !profileCard.complete && !(wizard.wiz && wizard.wiz.installBusy)
                                            onClicked: if (wizard.wiz) wizard.wiz.chooseProfile(profileCard.modelData.key)
                                        }
                                    }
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
                                    color: theme.text
                                    font.pixelSize: theme.fontBody + 1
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
                                        font.pixelSize: 11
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
                                                                        font.pixelSize: 10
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
                                                                        font.pixelSize: 10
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
                                                                font.pixelSize: 11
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
                                                        font.pixelSize: 11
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
                                                font.pixelSize: 11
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
                                                        font.pixelSize: 11
                                                    }
                                                    Text {
                                                        visible: Boolean(modelData.without)
                                                        Layout.fillWidth: true
                                                        text: "Kurulmazsa: " + (modelData.without || "")
                                                        textFormat: Text.PlainText
                                                        wrapMode: Text.WordWrap
                                                        color: modelData.ok ? theme.muted : theme.warning
                                                        font.pixelSize: 11
                                                    }
                                                    Text {
                                                        Layout.fillWidth: true
                                                        text: "Bellek: " + (modelData.ram || "—") + " · Kota: " + (modelData.quota || "—") + " · Güvenlik: " + (modelData.security || "—")
                                                        textFormat: Text.PlainText
                                                        wrapMode: Text.WordWrap
                                                        color: theme.subtle
                                                        font.pixelSize: 11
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
                                                        font.pixelSize: 11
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
                                    color: theme.text
                                    font.pixelSize: theme.fontBody + 1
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
                            font.pixelSize: 11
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
                            Text { text: "Yapay zekâ sağlayıcısını seçin"; color: theme.text; font.pixelSize: theme.fontTitle; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                            Text {
                                Layout.fillWidth: true; wrapMode: Text.WordWrap
                                color: theme.textSecondary; font.pixelSize: theme.fontSmall; lineHeight: 1.35
                                text: "Abonelik: ChatGPT veya Google hesabınızın aylık planıyla çalışır, istek başına ücret yoktur. API: her istek ayrıca ücretlendirilir (OpenRouter'da yalnız ücretsiz modeller kullanılır). Ücretli API anahtarı zorunlu değildir; seçiminizi daha sonra Ayarlar'dan değiştirebilirsiniz."
                            }
                        }

                        Repeater {
                            model: wizard.wiz ? wizard.wiz.providerGuides : []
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
                                        spacing: 8
                                        Text {
                                            Layout.fillWidth: true
                                            visible: Boolean(modelData.availability)
                                            text: modelData.availability || ""
                                            textFormat: Text.PlainText
                                            color: modelData.available ? theme.muted : theme.warning
                                            font.pixelSize: 11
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

                        Text {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap
                            color: theme.muted; font.pixelSize: 11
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
                            Text { text: "Hesabı bağlayın ve bağlantıyı test edin"; color: theme.text; font.pixelSize: theme.fontTitle; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; Layout.fillWidth: true }
                            Text {
                                Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                color: theme.textSecondary; font.pixelSize: theme.fontSmall
                                text: "Seçili sağlayıcı: " + (wizard.connSummary.provider || "yok") + " · Durum: " + (wizard.appBackend ? wizard.appBackend.status : "")
                            }
                        }

                        // Honest connection result: success only after a real test
                        Rectangle {
                            objectName: "wizardConnectionSummary"
                            Layout.fillWidth: true
                            implicitHeight: connSumCol.implicitHeight + 16
                            radius: 12
                            color: theme.background
                            border.color: wizard.connSummary.verified ? wizard.toneColor(wizard.connSummary.tone) : theme.border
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
                                    color: theme.muted; font.pixelSize: 11
                                }
                            }
                        }

                        // Subscription sign-in (only triggered when explicitly clicked by user)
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
                                Text { text: "Abonelik hesabıyla giriş (tarayıcıda resmî sayfa)"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold }
                                Flow {
                                    Layout.fillWidth: true
                                    spacing: 10
                                    ActionButton {
                                        objectName: "wizardConnectCodex"
                                        text: "ChatGPT (Codex) ile bağlan"
                                        accentFill: Boolean(wizard.appBackend && wizard.appBackend.chatProvider === "codex")
                                        glyph: "key"
                                        enabled: Boolean(wizard.appBackend && !wizard.appBackend.busy)
                                        onClicked: if (wizard.appBackend) { wizard.appBackend.setChatProvider("codex"); wizard.appBackend.connectCodex() }
                                    }
                                    ActionButton {
                                        objectName: "wizardConnectAcp"
                                        text: "Google ile bağlan (agy)"
                                        accentFill: Boolean(wizard.appBackend && wizard.appBackend.chatProvider === "antigravity_acp")
                                        glyph: "key"
                                        enabled: Boolean(wizard.appBackend && !wizard.appBackend.busy)
                                        onClicked: if (wizard.appBackend) { wizard.appBackend.setChatProvider("antigravity_acp"); wizard.appBackend.connectAntigravityAcp() }
                                    }
                                    ActionButton {
                                        objectName: "wizardTestConnectionBtn"
                                        text: (wizard.appBackend && wizard.appBackend.accountTesting) ? "Test ediliyor…" : "Bağlantıyı test et"
                                        glyph: "refresh"
                                        enabled: Boolean(wizard.appBackend && !wizard.appBackend.busy && !wizard.appBackend.accountTesting
                                            && (wizard.appBackend.chatProvider === "codex" || wizard.appBackend.chatProvider === "antigravity_acp"))
                                        onClicked: if (wizard.appBackend) wizard.appBackend.testAccountConnection()
                                    }
                                }
                                Text {
                                    objectName: "wizardAccountTestText"
                                    visible: text.length > 0
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    color: (wizard.appBackend && wizard.appBackend.accountTestState === "ok") ? theme.success
                                        : ((wizard.appBackend && (wizard.appBackend.accountTestState === "quota_limited" || wizard.appBackend.accountTestState === "testing")) ? theme.warning : theme.danger)
                                    font.pixelSize: 11
                                    text: (wizard.appBackend && (wizard.appBackend.chatProvider === "codex" || wizard.appBackend.chatProvider === "antigravity_acp"))
                                        ? (wizard.appBackend.accountTestMessage || "") : ""
                                }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                                    color: theme.muted; font.pixelSize: 11
                                    text: "Giriş sağlayıcının kendi sayfasında yapılır; Yaver parolanızı görmez. Bilgisayar başında değilseniz bu adımı atlayıp daha sonra Ayarlar → Hesaplar ve Abonelikler bölümünden bağlanabilirsiniz."
                                }
                            }
                        }

                        // API key (OpenAI API or OpenRouter free) + optional search keys, stored only in KWallet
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
                                    color: theme.muted; font.pixelSize: 11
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
                                    color: theme.accentSoft; font.pixelSize: 11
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
                                            color: ready ? theme.success : theme.muted; font.pixelSize: 11
                                        }
                                    }
                                    Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: modelData.purpose; color: theme.textSecondary; font.pixelSize: 12 }
                                    Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: "Kota: " + modelData.quota + " · Ücret: " + modelData.cost; color: theme.muted; font.pixelSize: 11 }
                                    Text { visible: modelData.service !== ""; Layout.fillWidth: true; wrapMode: Text.WordWrap; text: "Eklenmezse: " + modelData.without; color: theme.muted; font.pixelSize: 11 }
                                }
                            }
                        }
                        Text {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap
                            color: theme.subtle; font.pixelSize: 11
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
                                    color: theme.accentSoft; font.pixelSize: 11
                                    text: (wizard.appBackend && wizard.appBackend.integrations) ? wizard.appBackend.integrations.status : ""
                                }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                                    color: theme.muted; font.pixelSize: 11
                                    text: "Anahtarı kaydetmek arama yapmaz ve kota harcamaz. Denemek veya sıralamak için: Ayarlar → İnternet."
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
                                color: theme.muted; font.pixelSize: 11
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
                                Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; Layout.topMargin: 4; Layout.bottomMargin: 4 }
                                UiSwitch {
                                    objectName: "wizardDesktopEngineSwitch"
                                    text: "Masaüstü kontrolü"
                                    checked: Boolean(wizard.appBackend && wizard.appBackend.desktopEnginePermissionEnabled)
                                    onToggled: if (wizard.appBackend) wizard.appBackend.setDesktopEnginePermission(checked)
                                }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap
                                    color: theme.muted; font.pixelSize: 11; lineHeight: 1.4
                                    text: "Bu kalıcı bir KWin iznidir (.desktop kaydı); kendiliğinden kurulmaz. Kapattığında kayıt silinir. Motor ilk kullanımda arka planda derlenir; uçbirim gerekmez."
                                }
                                Text {
                                    objectName: "wizardDesktopEngineBuildText"
                                    visible: Boolean(wizard.appBackend && wizard.appBackend.desktopEngineBuildMessage && wizard.appBackend.desktopEngineBuildMessage.length > 0)
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    color: (wizard.appBackend && wizard.appBackend.desktopEngineBuildState === "ready") ? theme.success : theme.warning
                                    font.pixelSize: 11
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
                                    color: theme.muted; font.pixelSize: 11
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
                            color: theme.surface
                            border.width: 1
                            border.color: wizard.connSummary.verified ? theme.accentBorder : theme.warning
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
                                        ink: wizard.connSummary.verified ? wizard.toneColor(wizard.connSummary.tone) : theme.warning
                                    }
                                    Text {
                                        objectName: "wizardFinalConnectionText"
                                        Layout.fillWidth: true
                                        wrapMode: Text.WordWrap
                                        textFormat: Text.PlainText
                                        color: wizard.connSummary.verified ? wizard.toneColor(wizard.connSummary.tone) : theme.warning
                                        font.pixelSize: theme.fontSmall
                                        font.weight: Font.DemiBold
                                        text: "Yapay zekâ: " + (wizard.connSummary.provider ? (wizard.connSummary.provider + " · ") : "") + (wizard.connSummary.title || "")
                                            + (wizard.connSummary.verified ? "" : " — bağlantı doğrulanmadı; Yaver'i açtıktan sonra Ayarlar → Hesaplar ve Abonelikler bölümünden bağlanabilirsiniz.")
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    textFormat: Text.PlainText
                                    color: theme.textSecondary
                                    font.pixelSize: 11
                                    lineHeight: 1.4
                                    text: "Bileşenler: " + wizard.readyChecksCount + "/" + wizard.allChecks.length + " hazır"
                                        + (wizard.missingChecksCount > 0 ? (" (" + wizard.missingChecksCount + " eksik)") : "")
                                        + " · Çalışma modu: " + (wizard.appBackend ? wizard.appBackend.mode : "Sadece Öneri")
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
                                                font.pixelSize: 11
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
                                text: "'Yaver'i başlat' ile sihirbaz kapanır ve sohbet ekranı açılır. Sihirbazı dilediğiniz zaman Ayarlar → Genel → Kurulum sihirbazını aç üzerinden yeniden çalıştırabilirsiniz."
                            }
                        }
                    }
                }
            }
        }
        }
    }

    footer: Item {
        implicitHeight: footerRow.implicitHeight + theme.spaceMedium + 6
        RowLayout {
            id: footerRow
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.top: parent.top
            anchors.topMargin: 2
            width: Math.min(parent.width - theme.tilePadding * 2, wizard.contentMaxWidth)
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
                objectName: "wizardNext"
                accentFill: true
                enabled: !(wizard.wiz && wizard.wiz.installBusy)
                text: wizard.step === wizard.steps.length - 1 ? "Yaver'i başlat" : "İleri"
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
}

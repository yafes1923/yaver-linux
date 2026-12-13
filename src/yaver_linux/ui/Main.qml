import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

ApplicationWindow {
    id: window
    Theme { id: theme }
    width: 1420; height: 940
    minimumWidth: 760; minimumHeight: 700
    property bool backgroundLaunch: false
    visible: !backgroundLaunch
    onClosing: function(close) {
        if (backend.closeToTray && backend.hideWindowToTray())
            close.accepted = false
    }
    title: "Yaver Linux"
    color: theme.background
    property int page: 0
    property bool yaverFullscreen: false
    readonly property int settingsIndex: sections.length - 1
    // Stable page identities: tests and navigation use keys, never numeric positions.
    readonly property var pageKeys: ["overview", "yaver", "health", "security", "automation", "learning", "software", "hardware", "logs", "settings"]
    property var sections: ["Genel Bakış", "Yaver", "Sistem Sağlığı", "Güvenlik", "Otomasyon ve Görevler", "Öğrenme Merkezi", "Yazılım Bilgileri", "Donanım Bilgileri", "İşlem Kayıtları", "Ayarlar"]
    function pageIndex(key) { return pageKeys.indexOf(key) }
    function openPage(key) { var i = pageKeys.indexOf(key); if (i >= 0) page = i }
    function toggleYaverFullscreen() {
        yaverFullscreen = !yaverFullscreen
        window.visibility = yaverFullscreen ? Window.FullScreen : Window.Windowed
    }
    onPageChanged: {
        if (pageKeys[page] !== "yaver" && yaverFullscreen) {
            yaverFullscreen = false
            window.visibility = Window.Windowed
        }
    }
    palette.window: theme.windowBg
    palette.windowText: theme.text
    palette.text: theme.text
    palette.base: theme.inputBg
    palette.button: theme.buttonBg
    palette.buttonText: theme.text
    palette.highlight: theme.accentBorder
    Shortcut { objectName: "stopSpeechShortcut"; sequence: "Ctrl+Shift+Space"; context: Qt.ApplicationShortcut; onActivated: backend.voice.interruptSpeech() }

    Rectangle {
        id: sidebar; objectName: "navigationPanel"
        visible: backend.navigationOpen && !window.yaverFullscreen
        width: (backend.navigationOpen && !window.yaverFullscreen) ? (window.width < 950 ? 180 : Math.max(210,Math.min(244, window.width * .17))) : 0
        clip: true
        anchors.top: parent.top; anchors.bottom: parent.bottom; anchors.left: parent.left
        color: theme.sidebar
        Rectangle { width: 1; anchors.right: parent.right; height: parent.height; color: theme.borderSubtle }
        ColumnLayout {
            anchors.fill: parent; anchors.margins: window.height < 850 ? 14 : 20; spacing: window.height < 850 ? 8 : 12
            RowLayout {
                Layout.topMargin: 12; spacing: 12
                Rectangle {
                    width: window.height < 850 ? 40 : 50; height: width; radius: 12; color: theme.background; border.color: theme.accentBorder; clip: true
                    Image {
                        id: sidebarLogo
                        objectName: "sidebarLogo"
                        anchors.fill: parent; anchors.margins: 2
                        source: Qt.resolvedUrl("../../../assets/yaver-linux.svg")
                        sourceSize.width: 100
                        sourceSize.height: 100
                        fillMode: Image.PreserveAspectFit
                        smooth: true
                    }
                    Text {
                        objectName: "sidebarLogoFallback"
                        visible: sidebarLogo.status !== Image.Ready
                        anchors.centerIn: parent; text: "Y"; color: theme.accent; font.pixelSize: 24; font.weight: Font.DemiBold
                    }
                }
                Column {
                    spacing: 2
                    Text { text: "YAVER"; color: theme.text; font.pixelSize: 21; font.letterSpacing: 3; font.weight: Font.DemiBold }
                    Text { text: "L I N U X"; color: theme.accentSoft; font.pixelSize: 9; opacity: 0.78 }
                }
            }
            Text { Layout.topMargin: window.height < 850 ? 8 : 20; Layout.leftMargin: 10; text: "ÇALIŞMA ALANI"; color: theme.subtle; font.pixelSize: 9; font.letterSpacing: 1.8 }
            Repeater {
                model: window.sections
                delegate: NavItem {
                    objectName: "nav_" + window.pageKeys[index]
                    required property int index
                    required property string modelData
                    Layout.fillWidth: true
                    implicitHeight: window.height < 850 ? 36 : 40
                    glyph: ["home", "mic", "chip", "shield", "tasks", "bulb", "layers", "chip", "logs", "settings"][index]
                    text: modelData
                    selected: window.page === index
                    dot: index === window.settingsIndex
                    badgeCount: {
                        var key = window.pageKeys[index]
                        if (key === "learning") {
                            return (typeof learning !== "undefined" && learning && learning.counts)
                                ? Number(learning.counts.review_badge || 0)
                                : 0
                        }
                        if (!backend || !backend.automation) return 0
                        var act = backend.automation.guardianIssuesActive || []
                        if (key !== "security" && key !== "health") return 0
                        var n = 0
                        for (var i = 0; i < act.length; i++)
                            if ((act[i].domain || "health") === key) n++
                        return n
                    }
                    onClicked: window.page = index
                }
            }
            Item { Layout.fillHeight: true }
            Rectangle {
                objectName: "sidebarMotto"
                Layout.fillWidth: true; implicitHeight: window.height < 850 ? 88 : 146; radius: 16
                gradient: Gradient { GradientStop { position: 0; color: theme.mottoTop } GradientStop { position: 1; color: theme.mottoBottom } }
                border.color: theme.border
                Column {
                    anchors.centerIn: parent; width: parent.width - 28; spacing: window.height < 850 ? 6 : 14
                    Text { objectName: "mottoTitle"; width: parent.width; text: "ATATÜRK'ÜN İZİNDE."; color: theme.text; font.pixelSize: 14; font.weight: Font.Bold; fontSizeMode: Text.HorizontalFit; minimumPixelSize: 9; maximumLineCount: 1 }
                    Text { objectName: "mottoSubtitle"; width: parent.width; text: "Akıl ve bilim yolunda."; color: theme.textSecondary; font.pixelSize: 11; fontSizeMode: Text.HorizontalFit; minimumPixelSize: 9; maximumLineCount: 1 }
                    Rectangle { width: parent.width; height: 1; color: theme.accentBorder }
                    Text { objectName: "mottoTagline"; width: parent.width; text: "YAVER LINUX • TÜRKÇE ASİSTAN"; color: theme.accent; font.pixelSize: 9; fontSizeMode: Text.HorizontalFit; minimumPixelSize: 6; maximumLineCount: 1 }
                }
            }
            Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle }
            RowLayout {
                objectName: "sidebarFooterStatus"
                Layout.topMargin: 6; Layout.bottomMargin: 6; spacing: 8
                Rectangle {
                    visible: !(window.page === 0 && backend.orbPanelOpen)
                    width: 7; height: 7; radius: 4
                    color: backend.authenticated ? theme.success : theme.subtle
                }
                Column {
                    Layout.fillWidth: true
                    spacing: 3
                    Text {
                        objectName: "sidebarProviderStatus"
                        visible: !(window.page === 0 && backend.orbPanelOpen)
                        width: parent.width
                        elide: Text.ElideRight
                        textFormat: Text.PlainText
                        text: backend.authenticated
                            ? backend.providerBadgeText + (backend.selectedModelLabel ? " · " + backend.selectedModelLabel : "")
                            : backend.providerBadgeText
                        Accessible.name: text
                        color: theme.textSecondary
                        font.pixelSize: 11
                    }
                    Text { text: "v0.1.0  /  KDE & Wayland"; color: theme.subtle; font.pixelSize: 9 }
                }
            }
        }
    }

    ColumnLayout {
        id: workspace
        anchors.left: sidebar.right; anchors.right: parent.right; anchors.top: parent.top; anchors.bottom: parent.bottom
        anchors.leftMargin: window.yaverFullscreen ? 0 : (window.width < 950 ? 16 : 26)
        anchors.rightMargin: window.yaverFullscreen ? 0 : (window.width < 950 ? 16 : 26)
        anchors.topMargin: window.yaverFullscreen ? 0 : 24
        anchors.bottomMargin: window.yaverFullscreen ? 0 : 14
        spacing: window.yaverFullscreen ? 0 : (window.height < 850 ? 10 : 16)
        Loader {
            Layout.fillWidth: true
            active: window.pageKeys[window.page] !== "overview" && window.pageKeys[window.page] !== "yaver"
            visible: active
            sourceComponent: ConversationHeader {
                overview: false; pageTitle: window.sections[window.page]
                rootDialog: rootModeDialog
            }
        }

        StackLayout {
            Layout.fillWidth: true; Layout.fillHeight: true; currentIndex: window.page
            OverviewPage { rootDialog: rootModeDialog; animate: !backend.reducedMotion && !backend.orbPaused && window.visibility !== Window.Minimized && window.visible && window.active }
            YaverPage {
                id: yaverEnergyPage
                animate: !backend.reducedMotion && !backend.orbPaused && window.visibility !== Window.Minimized && window.visible && window.active
                fullscreenActive: window.yaverFullscreen
                onToggleFullscreenRequested: window.toggleYaverFullscreen()
                onOpenVoiceSettingsRequested: { window.openPage("settings"); settingsPage.currentCategory = 2 }
            }
            HealthSecurityPage { id: healthPage; scope: "health" }
            HealthSecurityPage { id: securityPage; scope: "security" }
            AutomationPage {}
            LearningCenterPage {}
            SoftwarePage {}
            HardwarePage {}
            LogsPage {}
            SettingsPage { id: settingsPage }
        }
        Text {
            Layout.fillWidth: true
            horizontalAlignment: Text.AlignRight
            text: backend.packages.busy ? backend.packages.state : backend.network.busy ? "Web verisi alınıyor…" : backend.busy ? "Yanıt hazırlanıyor…" : ""
            color: theme.subtle; font.pixelSize: 10
        }
    }

    Connections {
        target: backend
        function onVoiceSetupRequested() { window.page=window.settingsIndex; settingsPage.currentCategory=2 }
        function onConversationOpened() { window.page=0 }
        function onNotificationNavigateRequested(pageKey, detailId) {
            var idx = window.pageKeys.indexOf(pageKey)
            if (idx >= 0) window.page = idx
            if (detailId && pageKey === "security") securityPage.openIssue(detailId)
            else if (detailId && pageKey === "health") healthPage.openIssue(detailId)
            if (pageKey === "settings" && detailId === "updates") {
                settingsPage.currentCategory = 6
            }
        }
    }
    Connections {
        target: backend.voice
        function onApiConsentRequested() { transcriptionConsent.open() }
        function onChanged() { if (backend.voice.state !== "stt_permission" && transcriptionConsent.visible) transcriptionConsent.close() }
    }
    UiDialog {
        id: transcriptionConsent; objectName: "transcriptionConsent"; modal: true; anchors.centerIn: parent
        preferredWidth: 480; tone: "warning"; title: "Bu kayıt için ücretli ses tanıma izni"
        closePolicy: Popup.NoAutoClose
        footer: UiDialogActions {
            ActionButton { objectName: "allowTranscription"; text: "Bu kayıt için izin ver"; primary: true; DialogButtonBox.buttonRole: DialogButtonBox.AcceptRole }
            ActionButton { text: "Gönderme"; DialogButtonBox.buttonRole: DialogButtonBox.RejectRole }
        }
        onAccepted: backend.voice.confirmApiTranscription(true)
        onRejected: backend.voice.confirmApiTranscription(false)
        contentItem: Text { text: "Bu ses kaydı (en fazla 20 saniye) OpenAI API’ye gönderilecek ve API bakiyenden ücret düşebilir. ChatGPT aboneliği bunu karşılamaz. Onay yalnızca bu kayıt içindir; sonraki kayıtlar için yeniden sorulur. İptal edersen kayıt gönderilmez."; wrapMode: Text.WordWrap; color: theme.text }
    }
    SetupWizard {
        id: setupWizardDialog
        Component.onCompleted: if (typeof setupWizard !== "undefined" && setupWizard.needed && !window.backgroundLaunch) Qt.callLater(open)
        Connections {
            target: typeof setupWizard !== "undefined" ? setupWizard : null
            function onChanged() { if (setupWizard.needed && !setupWizardDialog.opened) setupWizardDialog.open() }
        }
    }

    UiDialog {
        id: rootModeDialog; objectName: "rootModeDialog"
        anchors.centerIn: parent
        preferredWidth: 460; tone: "root"; glyph: "shield"
        title: "Tam Yetki modu hakkında"
        footer: UiDialogActions {
            ActionButton { objectName: "confirmRootMode"; text: "Tam Yetki moduna geç"; primary: true; tone: "root"; glyph: "shield"; DialogButtonBox.buttonRole: DialogButtonBox.AcceptRole }
            ActionButton { text: "Vazgeç"; DialogButtonBox.buttonRole: DialogButtonBox.RejectRole }
        }
        onAccepted: backend.setMode("Root")
        contentItem: Text {
            text: "Yaver normal kullanıcı olarak çalışmaya devam eder. Paket değişiklikleri ve kritik sistem işlemleri için ayrıca onay vermen gerekir. Sistem yetkilendirmesi gerekirse şifreni yalnızca sistemin kendi penceresine gir."
            wrapMode: Text.WordWrap; color: theme.textSecondary; font.pixelSize: 13
        }
    }
}

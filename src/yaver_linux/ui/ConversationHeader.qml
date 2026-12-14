import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

ColumnLayout {
    id: header
    Theme { id: theme }
    property bool overview: true
    property string pageTitle: ""
    property var rootDialog: null
    readonly property bool panelHostsMode: false
    signal openHistoryRequested()
    spacing: 5

    property string currentDateTimeText: ""
    function refreshClock() {
        var now = new Date()
        var months = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran",
                      "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]
        var days = ["Pazar", "Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi"]
        var hh = (now.getHours() < 10 ? "0" : "") + now.getHours()
        var mm = (now.getMinutes() < 10 ? "0" : "") + now.getMinutes()
        header.currentDateTimeText = now.getDate() + " " + months[now.getMonth()] + " " + now.getFullYear()
            + " " + days[now.getDay()] + " · " + hh + ":" + mm
    }
    Component.onCompleted: refreshClock()
    Timer {
        interval: 15000
        running: header.visible
        repeat: true
        onTriggered: header.refreshClock()
    }



    GridLayout {
        id: topBar; Layout.fillWidth: true
        Layout.leftMargin: 0
        columns: width >= titleReserve + columnSpacing + tools.singleRowWidth ? 2 : 1; columnSpacing: 14; rowSpacing: 6
        readonly property real titleReserve: Math.max(150, Math.min(340, titleRow.implicitWidth))

        RowLayout {
            id: titleRow
            Layout.fillWidth: true
            Layout.minimumWidth: topBar.columns === 2 ? topBar.titleReserve : 0
            spacing: 10
            ActionButton {
                id: navToggle
                objectName: "toggleNavigation"
                compact: true
                quiet: true
                text: "☰"
                Accessible.name: backend.navigationOpen ? "Sol menüyü gizle" : "Sol menüyü aç"
                hint: backend.navigationOpen ? "Sol menüyü gizle" : "Sol menüyü aç"
                onClicked: backend.setNavigationOpen(!backend.navigationOpen)
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                Flow {
                    Layout.fillWidth: true
                    spacing: 10
                    Text {
                        id: titleLabel; objectName: "conversationTitle"
                        elide: Text.ElideRight; textFormat: Text.PlainText
                        text: header.overview ? "Merhaba" + (backend.addressName ? " " + backend.addressName : "") : header.pageTitle
                        color: theme.text; font.pixelSize: 20; font.weight: Font.DemiBold
                    }
                    Text {
                        id: headerDateTime
                        objectName: "headerDateTime"
                        visible: header.overview && header.currentDateTimeText.length > 0
                        text: header.currentDateTimeText
                        textFormat: Text.PlainText
                        color: theme.muted
                        font.pixelSize: 12
                        topPadding: 5
                        Accessible.role: Accessible.StaticText
                        Accessible.name: text
                    }
                }
                RowLayout {
                    id: chatSubtitleBar
                    objectName: "chatSubtitleBar"
                    visible: header.overview
                    Layout.fillWidth: true
                    spacing: 6
                    Text {
                        text: "SOHBET"
                        color: theme.textSecondary
                        font.pixelSize: 10
                        font.letterSpacing: 1.8
                        font.weight: Font.DemiBold
                    }
                    Text {
                        text: backend.memory.historyEnabled ? "·  Yazılı geçmiş kaydı açık" : "·  Geçici sohbet"
                        color: theme.subtle
                        font.pixelSize: 11
                        elide: Text.ElideRight
                        Layout.fillWidth: true
                    }
                }
            }
        }

        Flow {
            id: tools; objectName: "conversationTools"
            readonly property var buttons: [panelToggle, chatMenuButton, stopDesktopControlBtn, stopScreenShareBtn,
                                            screenShareTool, voiceToggle, modeBox, researchStatus,
                                            retryVoice, stopVoice, voiceSetup]
            readonly property real singleRowWidth: {
                let shown = buttons.filter(button => button.visible)
                return shown.reduce((width, button) => width + button.width, 0)
                    + Math.max(0, shown.length - 1) * spacing
            }
            Layout.fillWidth: true
            Layout.preferredWidth: singleRowWidth
            Layout.preferredHeight: implicitHeight
            layoutDirection: Qt.RightToLeft
            spacing: 6

            ActionButton {
                id: panelToggle; objectName: "toggleOrbPanel"
                compact: true
                visible: header.overview
                text: "Yaver paneli"
                checkable: true
                checked: backend.orbPanelOpen
                primary: checked
                Accessible.description: checked ? "Sağ Yaver panelini gizle" : "Sağ Yaver panelini göster"
                onClicked: backend.setOrbPanelOpen(checked)
            }
            ActionButton {
                id: chatMenuButton; objectName: "chatActionsMenuButton"
                compact: true
                quiet: true
                visible: header.overview
                text: "Sohbet ▾"
                hint: "Geçmiş, sohbeti kopyala ve yeni sohbet"
                onClicked: chatActionsMenu.open()
                Menu {
                    id: chatActionsMenu
                    objectName: "chatActionsMenu"
                    y: parent.height + 4
                    background: Rectangle {
                        implicitWidth: 176
                        color: theme.surface
                        border.color: theme.border
                        radius: theme.radiusControl
                    }
                    MenuItem {
                        objectName: "menuChatHistory"
                        text: "Geçmiş"
                        enabled: !backend.busy
                        onTriggered: header.openHistoryRequested()
                        contentItem: Text {
                            text: parent.text
                            color: parent.enabled ? theme.text : theme.subtle
                            font.pixelSize: 12
                            verticalAlignment: Text.AlignVCenter
                            leftPadding: 8
                        }
                    }
                    MenuItem {
                        objectName: "copyConversation"
                        text: "Sohbeti kopyala"
                        enabled: backend.messages.length > 0
                        onTriggered: backend.copyConversation()
                        contentItem: Text {
                            text: parent.text
                            color: parent.enabled ? theme.text : theme.subtle
                            font.pixelSize: 12
                            verticalAlignment: Text.AlignVCenter
                            leftPadding: 8
                        }
                    }
                    MenuItem {
                        objectName: "exportConversation"
                        text: "Sohbeti dışa aktar (.txt)"
                        enabled: backend.messages.length > 0
                        onTriggered: {
                            exportConvDialog.selectedFile = backend.defaultExportFileUrl()
                            exportConvDialog.open()
                        }
                        contentItem: Text {
                            text: parent.text
                            color: parent.enabled ? theme.text : theme.subtle
                            font.pixelSize: 12
                            verticalAlignment: Text.AlignVCenter
                            leftPadding: 8
                        }
                    }
                    MenuItem {
                        objectName: "menuNewChat"
                        text: "Yeni sohbet"
                        enabled: !backend.busy && backend.messages.length > 0
                        onTriggered: backend.clearConversation()
                        contentItem: Text {
                            text: parent.text
                            color: parent.enabled ? theme.text : theme.subtle
                            font.pixelSize: 12
                            verticalAlignment: Text.AlignVCenter
                            leftPadding: 8
                        }
                    }
                }
            }
            ActionButton {
                id: stopDesktopControlBtn; objectName: "stopDesktopControl"
                visible: header.overview && backend.desktopControlActive
                compact: true
                text: "Kontrolü durdur"
                onClicked: backend.stopDesktopControl()
            }
            ActionButton {
                id: stopScreenShareBtn; objectName: "stopScreenShare"
                visible: header.overview && (backend.screenActive || backend.screenPending)
                compact: true
                primary: true
                text: "Paylaşımı durdur"
                onClicked: backend.stopScreenShare()
            }
            Item {
                id: screenShareTool; objectName: "screenShareTool"
                visible: header.overview && !backend.screenActive && !backend.screenPending
                width: screenShare.implicitWidth
                height: screenShare.implicitHeight
                readonly property string sharingHelp: "Ekran paylaşımı, görüntüleri seçili bulut modeline aktarır. Pasif arka plan izlemesinde değişen görüntüler en sık 15 saniyede bir gönderilir; otonom masaüstü işlemlerinde ise yalnızca gerektiğinde anlık taze kare yakalanır. Paylaşımı durdurduğunda erişim kesilir."

                // The help remains discoverable when the mode disables sharing.
                HoverHandler { id: screenShareHover }
                ActionButton {
                    id: screenShare; objectName: "startScreenShare"
                    anchors.fill: parent
                    compact: true
                    focusPolicy: Qt.NoFocus
                    glyph: "screen"
                    text: "Ekran paylaş"
                    enabled: backend.screenSharingAllowed && !backend.screenPending && !backend.screenActive
                    onClicked: backend.startScreenShare()
                    Accessible.description: screenShareTool.sharingHelp
                }
                UiTooltip {
                    id: screenShareTip
                    parent: screenShareTool
                    visible: screenShareHover.hovered || screenShare.activeFocus
                    delay: 450
                    width: Math.min(320, header.width)
                    x: screenShareTool.width - width
                    y: screenShareTool.height + 6
                    padding: 10
                    text: screenShareTool.sharingHelp
                }
            }
            ActionButton {
                id: voiceToggle; objectName: "voiceSessionToggle"
                compact: true
                focusPolicy: Qt.NoFocus
                glyph: "mic"
                text: backend.voice.continuous ? "Görüşmeyi bitir" : backend.voice.canStop ? "Sesi durdur" : "Sesli görüşme"
                primary: backend.voice.continuous
                enabled: backend.voice.canStop || (!backend.busy && backend.voice.canRecord)
                onClicked: backend.voice.continuous ? backend.endVoiceConversation() : backend.voice.canStop ? backend.voice.interruptSpeech() : backend.voice.start(true)
                hint: backend.voice.continuous ? "Sesli görüşmeyi kapat (aktif görev yazılı olarak devam eder)" : backend.voice.canStop ? "Yalnız seslendirmeyi durdur (yanıt/görev devam eder)" : (backend.voice.displayState + (backend.voice.state === "error" ? " · " + backend.voice.status : ""))
            }
            // Single canonical Öneri / Root selector in the compact header (zero duplication across views)
            ModeSelector {
                id: modeBox
                rootDialog: header.rootDialog
                visible: true
                width: 128; height: 34
            }
            // Compact status trigger only when right panel is closed
            ResearchStatus {
                id: researchStatus
                visible: header.overview && !backend.orbPanelOpen
                compactHeader: true
            }
            ActionButton { id: retryVoice; objectName: "retryVoice"; compact: true; focusPolicy: Qt.NoFocus; text: "Yeniden dene"; visible: backend.voice.canRetry; onClicked: backend.voice.retry() }
            ActionButton { id: stopVoice; objectName: "stopSpeech"; compact: true; focusPolicy: Qt.NoFocus; text: "Sesi durdur"; visible: backend.voice.continuous && backend.voice.canStop && backend.voice.state !== "listening" && backend.voice.state !== "error"; onClicked: backend.voice.interruptSpeech(); hint: "Ctrl+Shift+Space · Yalnız seslendirmeyi sustur (yanıt/görev devam eder)" }
            ActionButton { id: voiceSetup; objectName: "voiceSetup"; compact: true; visible: !backend.voice.canRecord; text: "Ses ayarları"; quiet: true; onClicked: backend.showVoiceSetup(); hint: "Türkçe ses modellerini ve mikrofon durumunu kontrol et" }
        }
    }

    RowLayout {
        visible: header.overview && (backend.screenActive || backend.screenPending || backend.desktopControlActive)
        Layout.fillWidth: true
        spacing: 8
        Text { objectName: "screenShareStatus"; Layout.fillWidth: true; text: backend.screenStatus; wrapMode: Text.WordWrap; color: backend.desktopControlActive ? theme.success : theme.accent; font.pixelSize: 12; textFormat: Text.PlainText }
    }

    FileDialog {
        id: exportConvDialog
        title: "Sohbeti UTF-8 metin (.txt) olarak dışa aktar"
        fileMode: FileDialog.SaveFile
        nameFilters: ["Metin dosyası (*.txt)"]
        defaultSuffix: "txt"
        acceptLabel: "Kaydet"
        rejectLabel: "Vazgeç"
        onAccepted: backend.exportConversation(selectedFile.toString())
    }
}

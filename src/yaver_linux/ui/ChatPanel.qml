import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts
import QtQuick.Window

Rectangle {
    id: panel; objectName: "chatPanel"
    Theme { id: theme }
    color: "transparent"; radius: 20; border.color: "transparent"
    property alias draft: composer.text
    readonly property bool empty: history.count === 0
    readonly property var stageFeed: backend.stage || null  // read here so that it follows the first request from its start
    function openHistoryDialog() {
        backend.memory.searchHistory("")
        savedChats.open()
    }
    FileDialog {
        id: attachDialog
        objectName: "attachFileDialog"
        title: "Sohbete dosya ekle"
        fileMode: FileDialog.OpenFiles
        acceptLabel: "Aç"
        rejectLabel: "Vazgeç"
        nameFilters: [
            "Desteklenen dosyalar (*.png *.jpg *.jpeg *.webp *.pdf *.txt *.md *.markdown *.docx *.py *.js *.ts *.jsx *.tsx *.qml *.c *.h *.cpp *.hpp *.rs *.go *.java *.sh *.bash *.zsh *.sql *.html *.css *.xml *.json *.jsonl *.csv *.tsv *.toml *.yaml *.yml *.ini *.conf *.cfg *.log *.service *.timer *.desktop)",
            "Görseller (*.png *.jpg *.jpeg *.webp)",
            "Belgeler (*.pdf *.docx *.txt *.md)",
            "Kod, yapılandırma ve günlükler (*.py *.js *.ts *.qml *.json *.csv *.toml *.yaml *.yml *.conf *.log)"
        ]
        onAccepted: backend.attachFiles(selectedFiles)
    }
    UiDialog {
        id: savedChats; objectName: "savedConversations"; parent: Overlay.overlay; anchors.centerIn: parent; modal: true; width: Math.min(parent.width - 40, 700); height: Math.min(parent.height - 60, 500)
        title: "Konuşma geçmişi"; glyph: "clock"
        footer: UiDialogActions { ActionButton { Layout.fillWidth: true; text: "Kapat"; onClicked: savedChats.close() } }
        ColumnLayout {
            anchors.fill: parent
            RowLayout {
                UiSearchField { id: chatSearch; Layout.fillWidth: true; placeholderText: "Konuşma başlığında ve metninde ara"; onAccepted: backend.memory.searchHistory(text) }
                ActionButton { text: "Ara"; enabled: !backend.memory.busy; onClicked: backend.memory.searchHistory(chatSearch.text) }
            }
            EmptyState { Layout.fillWidth: true; objectName: "chatHistoryEmpty"; visible: backend.memory.ready && !backend.memory.busy && backend.memory.conversations.length === 0; text: "Gösterilecek konuşma kaydı yok" }
            ListView {
                Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 8; model: backend.memory.conversations
                ScrollBar.vertical: UiScrollBar {}
                delegate: RowLayout {
                    required property var modelData; width: ListView.view.width
                    Text { Layout.fillWidth: true; text: modelData.title + " · " + backend.formatDateTime(modelData.updated); textFormat: Text.PlainText; elide: Text.ElideRight; color: theme.textSecondary }
                    ActionButton { text: "Aç"; enabled: !backend.busy && !backend.memory.busy; onClicked: { backend.openConversation(modelData.id); savedChats.close() } }
                    ActionButton { text: "Sil"; enabled: !backend.busy && !backend.memory.busy; onClicked: { eraseChat.chatId = modelData.id; eraseChat.open() } }
                }
            }
            RowLayout {
                ActionButton { text: "Önceki 100 konuşma"; enabled: !backend.memory.busy; onClicked: backend.memory.historyPage(-1) }
                ActionButton { text: "Sonraki 100 konuşma"; enabled: !backend.memory.busy && backend.memory.conversations.length === 100; onClicked: backend.memory.historyPage(1) }
            }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; text: backend.memory.status; textFormat: Text.PlainText; color: theme.muted }
        }
    }
    UiDialog {
        id: eraseChat; property string chatId: ""; parent: Overlay.overlay; anchors.centerIn: parent; modal: true
        title: "Seçilen konuşma silinsin mi?"; tone: "warning"
        footer: UiDialogActions {
            ActionButton { text: "Vazgeç"; onClicked: eraseChat.reject() }
            ActionButton { text: "Sil"; primary: true; tone: "danger"; onClicked: eraseChat.accept() }
        }
        onAccepted: backend.deleteConversation(chatId)
    }
    ColumnLayout {
        anchors.fill: parent
        anchors.leftMargin: panel.width < 600 ? 10 : 18
        anchors.rightMargin: panel.width < 600 ? 10 : 18
        anchors.topMargin: 2
        anchors.bottomMargin: panel.width < 600 ? 10 : 14
        spacing: panel.width < 600 ? 6 : 8
        Notice {
            objectName: "chatErrorBanner"
            copyable: true
            Layout.fillWidth: true
            tone: "error"
            text: backend.errorMessage
            dismissible: true
            readonly property var latestMessage: backend.messages.length ? backend.messages[backend.messages.length - 1] : null
            visible: text.length > 0 && text !== backend.authRequiredMessage && !(latestMessage && latestMessage.role === "assistant"
                     && latestMessage.status === "Tamamlanamadı" && latestMessage.text === text)
            onDismissed: backend.dismissError()
        }
        Rectangle {
            objectName: "authConnectCard"
            visible: backend.authRequiredMessage.length > 0
            Layout.fillWidth: true
            implicitHeight: authConnectCol.implicitHeight + 24
            radius: theme.radiusCard
            color: theme.surface
            border.color: theme.info
            ColumnLayout {
                id: authConnectCol
                anchors.fill: parent
                anchors.margins: 10
                spacing: 8
                Text {
                    Layout.fillWidth: true
                    text: backend.authRequiredMessage
                    textFormat: Text.PlainText
                    color: theme.text
                    font.pixelSize: 12
                    wrapMode: Text.WordWrap
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    ActionButton {
                        objectName: "connectAndResumeButton"
                        text: backend.authRequiredButtonLabel
                        primary: true
                        enabled: !backend.busy
                        onClicked: backend.connectAndResumePendingRequest()
                    }
                    ActionButton {
                        objectName: "dismissAuthConnectButton"
                        text: "Kapat"
                        quiet: true
                        onClicked: backend.dismissAuthRequired()
                    }
                    Item { Layout.fillWidth: true }
                }
            }
        }
        Rectangle {
            objectName: "visionOfferCard"
            visible: backend.visionOfferPending
            Layout.fillWidth: true
            implicitHeight: visionOfferCol.implicitHeight + 20
            radius: theme.radiusControl
            color: theme.surfaceAlt
            border.color: theme.accent
            ColumnLayout {
                id: visionOfferCol
                anchors.fill: parent
                anchors.margins: 10
                spacing: 8
                Text {
                    Layout.fillWidth: true
                    text: "Bu isteği tamamlamak için ekran paylaşımı izni gerekiyor. İzin verdikten sonra isteğiniz otomatik olarak devam edecektir."
                    textFormat: Text.PlainText
                    color: theme.text
                    font.pixelSize: 12
                    wrapMode: Text.WordWrap
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    ActionButton {
                        objectName: "authorizeVisionTaskButton"
                        text: "Ekran Paylaşımını Başlat ve Devam Et"
                        primary: true
                        enabled: !backend.busy
                        onClicked: backend.authorizePendingVisionTask()
                    }
                    ActionButton {
                        objectName: "dismissVisionOfferButton"
                        text: "Vazgeç"
                        quiet: true
                        onClicked: backend.dismissVisionOffer()
                    }
                    Item { Layout.fillWidth: true }
                }
            }
        }
        Rectangle {
            objectName: "geminiFallbackOfferCard"
            visible: backend.quotaFallbackOffer.length > 0
            Layout.fillWidth: true
            implicitHeight: fallbackCol.implicitHeight + 20
            radius: theme.radiusControl
            color: theme.surfaceAlt
            border.color: theme.accent
            ColumnLayout {
                id: fallbackCol
                anchors.fill: parent
                anchors.margins: 10
                spacing: 8
                Text {
                    Layout.fillWidth: true
                    text: backend.quotaFallbackOffer
                    textFormat: Text.PlainText
                    color: theme.text
                    font.pixelSize: 12
                    wrapMode: Text.WordWrap
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    ActionButton { objectName: "acceptGeminiFallbackButton"; text: "Gemini'ye Geç"; primary: true; enabled: !backend.busy; onClicked: backend.acceptGeminiFallback() }
                    ActionButton { objectName: "dismissGeminiFallbackButton"; text: "Kapat"; quiet: true; onClicked: backend.dismissGeminiFallback() }
                    Item { Layout.fillWidth: true }
                }
            }
        }
        Rectangle {
            objectName: "desktopEnginePermissionOfferCard"
            visible: Boolean(backend.pendingDesktopEngineTask && backend.pendingDesktopEngineTask.length > 0)
            Layout.fillWidth: true
            implicitHeight: motorOfferCol.implicitHeight + 20
            radius: theme.radiusControl
            color: theme.surfaceAlt
            border.color: theme.accent
            ColumnLayout {
                id: motorOfferCol
                anchors.fill: parent
                anchors.margins: 10
                spacing: 8
                Text {
                    Layout.fillWidth: true
                    text: "Bu masaüstü görevi için \"Masaüstü kontrolü\" iznini açmak ister misin? Bu kalıcı bir KWin iznidir ve Ayarlar'dan istediğin zaman kapatabilirsin."
                    textFormat: Text.PlainText
                    color: theme.text
                    font.pixelSize: 12
                    wrapMode: Text.WordWrap
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    ActionButton { objectName: "enableDesktopEngineButton"; text: "Masaüstü kontrolünü aç ve çalıştır"; primary: true; onClicked: backend.enableDesktopEngineAndRetry() }
                    ActionButton { objectName: "dismissDesktopEngineButton"; text: "Vazgeç"; quiet: true; onClicked: backend.dismissDesktopEngineOffer() }
                    Item { Layout.fillWidth: true }
                }
            }
        }
        RowLayout {
            visible: backend.network.busy
            UiBusy { objectName: "chatSearchProgress"; running: backend.network.busy; Layout.preferredWidth: 24; Layout.preferredHeight: 24 }
            Text { Layout.fillWidth: true; text: backend.network.status; textFormat: Text.PlainText; color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap }
        }
        Text {
            objectName: "voiceTranscriptBanner"
            Layout.fillWidth: true
            visible: backend.voice.transcript.length > 0 && (backend.voice.active || backend.voice.state === "transcribing" || backend.voice.state === "thinking")
            text: "Duyulan: " + backend.voice.transcript
            textFormat: Text.PlainText
            elide: Text.ElideRight; color: theme.muted; font.pixelSize: 12
        }
        ListView {
            id: history; objectName: "messageHistory"
            Layout.fillWidth: true; Layout.fillHeight: true
            clip: true; spacing: 10; model: backend.chatModel
            Loader {
                parent: history; anchors.fill: history
                active: panel.empty && !backend.busy
                sourceComponent: HomeWelcome {
                    objectName: "homeWelcome"
                    onChosen: text => { composer.text = text; composer.cursorPosition = text.length; composer.forceActiveFocus() }
                }
            }
            cacheBuffer: 4000
            property string activeVideoId: ""
            property bool followTail: true
            property bool _autoScrolling: false
            property bool _tailChanged: false
            property bool _earlierGrew: false
            boundsBehavior: Flickable.StopAtBounds
            Timer {
                id: followTimer
                interval: 40
                repeat: false
                onTriggered: {
                    const tail = history._tailChanged
                    const earlier = history._earlierGrew
                    history._tailChanged = false
                    history._earlierGrew = false
                    if (!history.followTail || history.moving || history.count <= 0) return
                    if (!tail) {
                        if (!earlier) {
                            if (history.atYEnd) return
                        } else {
                            // An earlier row grew: reposition only when that really pushed the end out of view.
                            if (history.count > 1 && history.atYEnd) {
                                history.forceLayout()
                            }
                            if (history.atYEnd) return
                        }
                    }
                    history._autoScrolling = true
                    history.positionViewAtIndex(history.count - 1, ListView.End)
                    Qt.callLater(history._clearAutoScroll)
                }
            }
            function _clearAutoScroll() {
                history._autoScrolling = false
            }
            function followLatest() {
                if (followTail && !moving && !_autoScrolling && count > 0 && !followTimer.running) {
                    followTimer.start()
                }
            }
            ScrollBar.vertical: UiScrollBar { }
            onCountChanged: { _tailChanged = true; followLatest() }
            // Follow real growth only: a message getting taller (streaming, or an earlier answer's pictures arriving
            // after the next turn began, which left the newest messages below the view). contentHeight
            // itself is an estimate from the delegates that exist, so it changes whenever positioning creates a
            // different set of them; following it looped forever on reopened chats (2026-12-13, ~9 GB).
            function tailGrew(row) {
                if (_autoScrolling) return
                if (row === count - 1) _tailChanged = true
                else _earlierGrew = true
                followLatest()
            }
            onMovementStarted: {
                followTimer.stop()
                followTail = false
            }
            onMovementEnded: followTail = atYEnd
            delegate: Item {
                id: messageRow
                required property var modelData
                required property int index
                onHeightChanged: history.tailGrew(index)
                readonly property bool isUser: modelData.role === "user"
                readonly property real availableWidth: Math.max(220, history.width - 14)
                readonly property real chatLeftInset: availableWidth >= 820 ? 34 : (availableWidth >= 600 ? 18 : 6)
                readonly property real chatRightInset: availableWidth >= 820 ? 18 : 6
                readonly property real contentSpan: Math.max(220, availableWidth - chatLeftInset - chatRightInset)
                readonly property real maxUserWidth: availableWidth < 560 ? contentSpan * 0.88 : Math.min(contentSpan * 0.68, 900)
                readonly property real maxAssistantWidth: availableWidth < 560 ? contentSpan : Math.min(contentSpan * 0.94, 1500)
                readonly property bool hasRichCards: ((modelData.weather || []).length > 0
                    || !!modelData.briefingCard
                    || (modelData.disks || []).length > 0
                    || (modelData.images || []).length > 0
                    || (modelData.files || []).length > 0
                    || !!modelData.showSources
                    || !!modelData.details
                    || (modelData.diskWarnings || []).length > 0
                    || (modelData.text || "").indexOf("\n|") >= 0
                    || (modelData.text || "").indexOf("|") === 0
                    || (modelData.text || "").indexOf("```jarvis-") >= 0
                    || (modelData.text || "").indexOf("```yaver-") >= 0
                    || !!modelData.taskSummary
                    || !!modelData.taskFeedback
                    || (!isUser && (modelData.status === "Yanıtlanıyor" || modelData.status === "Yanıt bekleniyor") && ((modelData.progressText || "").length > 0 || (panel.stageFeed !== null && panel.stageFeed.running)))
                    || (modelData.shownText || "").length > 0
                    || (modelData.text || "").indexOf("\n### ") >= 0)
                readonly property bool hasCommand: !isUser && (modelData.text || "").includes("```")
                readonly property bool isLongText: (modelData.text || "").length > 240
                width: availableWidth; height: bubble.height
                Text {
                    id: textMeasure
                    visible: false
                    text: messageRow.isLongText ? "" : (modelData.text || "")
                    textFormat: Text.PlainText
                    font.family: "Noto Sans"
                    font.pixelSize: 15
                }
                Rectangle {
                    id: bubble; objectName: "messageBubble"
                    clip: true
                    readonly property real desiredContentWidth: messageRow.isLongText
                        ? messageRow.maxAssistantWidth
                        : (Math.max(headerRow.implicitWidth, textMeasure.implicitWidth) + 34)
                    width: messageRow.isUser
                        ? Math.min(messageRow.maxUserWidth, Math.max(128, desiredContentWidth))
                        : (messageRow.hasRichCards
                            ? messageRow.maxAssistantWidth
                            : Math.min(messageRow.maxAssistantWidth, Math.max(messageRow.hasCommand ? 365 : 200, desiredContentWidth + 16)))
                    x: messageRow.isUser
                        ? Math.max(messageRow.chatLeftInset, messageRow.width - width - messageRow.chatRightInset)
                        : messageRow.chatLeftInset
                    height: messageColumn.implicitHeight + 28
                    gradient: Gradient {
                        GradientStop { position: 0; color: modelData.status === "Tamamlanamadı" ? theme.dangerBg : messageRow.isUser ? theme.userBubbleTop : theme.assistantBubbleTop }
                        GradientStop { position: 1; color: modelData.status === "Tamamlanamadı" ? theme.dangerBgBottom : messageRow.isUser ? theme.userBubbleBottom : theme.assistantBubbleBottom }
                    }
                    border.color: modelData.status === "Tamamlanamadı" ? theme.dangerBorder : messageRow.isUser ? theme.userBubbleBorder : theme.assistantBubbleBorder
                    radius: 16
                    MouseArea {
                        anchors.fill: parent
                        acceptedButtons: Qt.RightButton
                        onPressed: function(mouse) {
                            bubbleContextMenu.popup()
                            mouse.accepted = true
                        }
                    }
                    Menu {
                        id: bubbleContextMenu
                        objectName: "bubbleContextMenu"
                        background: Rectangle {
                            implicitWidth: 176
                            color: theme.surface
                            border.color: theme.border
                            radius: theme.radiusControl
                        }
                        MenuItem {
                            objectName: "bubbleContextCopyMessage"
                            text: "Mesajı kopyala"
                            onTriggered: backend.copyChatMessage(messageRow.index)
                            contentItem: Text {
                                text: parent.text
                                color: theme.text
                                font.pixelSize: 12
                                verticalAlignment: Text.AlignVCenter
                                leftPadding: 8
                            }
                        }
                    }
                    ColumnLayout {
                        id: messageColumn
                        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 14; spacing: 8
                        readonly property bool isResponding: !messageRow.isUser && (modelData.status === "Yanıtlanıyor" || modelData.status === "Yanıt bekleniyor")
                        // The steps of the request that runs now; they come from stage.py, as on the Yaver page.
                        readonly property var feed: isResponding && panel.stageFeed !== null && panel.stageFeed.running ? panel.stageFeed : null
                        readonly property var liveSteps: feed ? feed.progress : []
                        readonly property bool hasProgressData: (modelData.progressText || "").length > 0
                            || (liveSteps.length > 0 && (modelData.text || "").length === 0)
                        readonly property bool showProgressStrip: isResponding && hasProgressData
                        readonly property bool isAwaitingAuthorization: !messageRow.isUser && (
                            modelData.status === "Yetkilendirme bekleniyor"
                            || (!!modelData.taskSummary && modelData.taskSummary.status === "awaiting_authorization")
                        )
                        readonly property bool isAwaitingApprovalStatus: !messageRow.isUser && (
                            modelData.status === "Onay bekliyor"
                            || isAwaitingAuthorization
                            || (!!modelData.taskSummary && modelData.taskSummary.status === "awaiting_approval")
                        )
                        readonly property string displayStatusText: isAwaitingAuthorization
                            ? "Yetkilendirme bekleniyor"
                            : (isAwaitingApprovalStatus ? "Onay bekliyor" : (modelData.status || ""))
                        RowLayout {
                            id: headerRow
                            spacing: 8
                            Rectangle {
                                width: 28; height: 28; radius: theme.radiusControl - 1; color: messageRow.isUser ? theme.navActiveTop : theme.background; border.color: messageRow.isUser ? theme.border : theme.accentBorder
                                LineIcon { anchors.centerIn: parent; width: 17; height: 17; kind: modelData.status === "Tamamlanamadı" ? "alert" : "user"; visible: messageRow.isUser || modelData.status === "Tamamlanamadı"; ink: modelData.status === "Tamamlanamadı" ? theme.danger : theme.textSecondary }
                                Image { anchors.fill: parent; anchors.margins: 3; visible: !messageRow.isUser && modelData.status !== "Tamamlanamadı"; source: Qt.resolvedUrl("../assets/yaver-linux.png"); sourceSize.width: 56; sourceSize.height: 56; fillMode: Image.PreserveAspectFit; smooth: true; mipmap: true }
                            }
                            Text { text: messageRow.isUser ? "Sen" : "Yaver"; color: messageRow.isUser ? theme.textSecondary : theme.accent; font.pixelSize: 12; font.weight: Font.DemiBold; font.letterSpacing: 0.6 }
                            Text { text: backend.displayMessageTime(modelData.time || ""); color: theme.subtle; font.pixelSize: 12 }
                            Text {
                                objectName: "messageStatusLabel"
                                visible: messageColumn.displayStatusText.length > 0 && !messageColumn.showProgressStrip
                                text: messageColumn.displayStatusText
                                textFormat: Text.PlainText
                                color: messageColumn.isAwaitingAuthorization
                                    ? theme.info
                                    : (messageColumn.isAwaitingApprovalStatus ? theme.warning : theme.muted)
                                font.pixelSize: 12
                                font.weight: messageColumn.isAwaitingApprovalStatus ? Font.DemiBold : Font.Normal
                            }
                        }
                        readonly property bool hasStructuredWeather: (modelData.text || "").indexOf("```jarvis-weather") >= 0
                        WeatherCard {
                            objectName: "structuredWeatherCard"
                            visible: !!modelData.weatherCard && !messageColumn.hasStructuredWeather
                            weatherData: modelData.weatherCard || ({})
                            Layout.fillWidth: true
                        }
                        Text { visible: (modelData.weather || []).length > 0 && !messageColumn.hasStructuredWeather && !modelData.weatherCard; Layout.fillWidth: true; text: (modelData.text || "").split("\n")[0]; textFormat: Text.PlainText; color: theme.text; font.pixelSize: 18; font.weight: Font.DemiBold }
                        Text {
                            objectName: "weatherCurrentLine"
                            readonly property string currentText: {
                                var ls = (modelData.text || "").split("\n")
                                return ls.length > 1 && ls[1].indexOf("Şu an:") === 0 ? ls[1] : ""
                            }
                            visible: (modelData.weather || []).length > 0 && !messageColumn.hasStructuredWeather && currentText.length > 0
                            Layout.fillWidth: true
                            text: currentText
                            textFormat: Text.PlainText
                            wrapMode: Text.WordWrap
                            color: theme.textSecondary
                            font.pixelSize: 13
                        }
                        Repeater {
                            model: messageColumn.hasStructuredWeather ? [] : (modelData.weather || [])
                            delegate: Rectangle {
                                required property var modelData
                                objectName: "weatherCard"
                                Layout.fillWidth: true; implicitHeight: forecastText.implicitHeight + 24
                                color: theme.surfaceAlt; radius: theme.radiusControl; border.color: theme.border
                                Text { id: forecastText; objectName: "forecastText"; anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 12; text: modelData.summary; textFormat: Text.PlainText; wrapMode: Text.WordWrap; color: theme.text; font.pixelSize: 15 }
                            }
                        }
                        Repeater {
                            model: modelData.disks || []
                            delegate: DiskCard { required property var modelData; diskData: modelData }
                        }
                        Text { visible: (modelData.diskWarnings || []).length > 0; Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText; color: theme.warning; text: (modelData.diskWarnings || []).join("\n") }
                        Text { visible: modelData.status === "Tamamlanamadı"; Layout.fillWidth: true; text: "İşlem tamamlanamadı"; color: theme.danger; font.pixelSize: 13; font.weight: Font.DemiBold }
                        Text { visible: modelData.status === "Kısmen tamamlandı" && !messageColumn.isAwaitingApprovalStatus; Layout.fillWidth: true; text: "İşlem kısmen tamamlandı"; color: theme.warning; font.pixelSize: 13; font.weight: Font.DemiBold }
                        Text { objectName: "providerSwitchNote"; visible: !messageRow.isUser && (modelData.providerNote || "").length > 0; Layout.fillWidth: true; text: modelData.providerNote || ""; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12; font.italic: true; textFormat: Text.PlainText }
                        Flow {
                            objectName: "messageAttachments"
                            visible: (modelData.attachments || []).length > 0
                            Layout.fillWidth: true
                            spacing: 6
                            Repeater {
                                model: modelData.attachments || []
                                delegate: Rectangle {
                                    required property var modelData
                                    height: 30
                                    width: Math.min(260, sentAttRow.implicitWidth + 16)
                                    radius: 8
                                    color: theme.surfaceAlt
                                    border.color: modelData.injectionDetected ? theme.warning : theme.border
                                    RowLayout {
                                        id: sentAttRow
                                        anchors.fill: parent
                                        anchors.leftMargin: 8
                                        anchors.rightMargin: 8
                                        spacing: 6
                                        Image {
                                            visible: (modelData.previewUrl || "").length > 0
                                            source: modelData.previewUrl || ""
                                            Layout.preferredWidth: 18
                                            Layout.preferredHeight: 18
                                            fillMode: Image.PreserveAspectCrop
                                            cache: false
                                        }
                                        LineIcon {
                                            visible: (modelData.previewUrl || "").length === 0
                                            kind: "file"
                                            Layout.preferredWidth: 15
                                            Layout.preferredHeight: 15
                                            ink: theme.accent
                                        }
                                        Text {
                                            text: modelData.filename || ""
                                            textFormat: Text.PlainText
                                            elide: Text.ElideMiddle
                                            Layout.maximumWidth: 155
                                            color: theme.text
                                            font.pixelSize: 12
                                        }
                                        Text {
                                            text: modelData.sizeLabel || ""
                                            textFormat: Text.PlainText
                                            color: theme.subtle
                                            font.pixelSize: 12
                                        }
                                    }
                                }
                            }
                        }
                        Rectangle {
                            id: welcomeBriefingCard
                            objectName: "welcomeBriefingCard"
                            visible: !!modelData.briefingCard
                            Layout.fillWidth: true
                            implicitHeight: briefCol.implicitHeight + 24
                            radius: 14
                            color: theme.surfaceAlt
                            readonly property var bc: modelData.briefingCard || ({})
                            readonly property color bcTone: bc.status_tone === "critical" ? theme.danger
                                : (bc.status_tone === "warning" ? theme.warning
                                : (bc.status_tone === "partial" ? theme.accentSoft : theme.success))
                            border.width: 1
                            border.color: Qt.rgba(bcTone.r, bcTone.g, bcTone.b, 0.42)
                            ColumnLayout {
                                id: briefCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                                spacing: 8
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 8
                                    Text {
                                        objectName: "welcomeBriefingTitle"
                                        Layout.fillWidth: true
                                        text: String(welcomeBriefingCard.bc.title_tr || "")
                                        color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold
                                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                    Rectangle {
                                        implicitWidth: bcBadge.implicitWidth + 14; implicitHeight: 22; radius: 9
                                        color: Qt.rgba(welcomeBriefingCard.bcTone.r, welcomeBriefingCard.bcTone.g, welcomeBriefingCard.bcTone.b, 0.16)
                                        border.width: 1; border.color: Qt.rgba(welcomeBriefingCard.bcTone.r, welcomeBriefingCard.bcTone.g, welcomeBriefingCard.bcTone.b, 0.45)
                                        Text {
                                            id: bcBadge
                                            anchors.centerIn: parent
                                            text: String(welcomeBriefingCard.bc.status_badge_tr || "")
                                            color: welcomeBriefingCard.bcTone
                                            font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText
                                        }
                                    }
                                }
                                Repeater {
                                    model: welcomeBriefingCard.bc.items || []
                                    delegate: RowLayout {
                                        required property var modelData
                                        Layout.fillWidth: true; spacing: 8
                                        Rectangle {
                                            width: 6; height: 6; radius: 3; Layout.alignment: Qt.AlignVCenter
                                            color: modelData.tone === "critical" ? theme.danger
                                                : (modelData.tone === "warning" ? theme.warning
                                                : (modelData.tone === "ok" ? theme.success
                                                : (modelData.tone === "accent" ? theme.accent : theme.muted)))
                                        }
                                        Text {
                                            text: String(modelData.label || "") + ":"
                                            color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(modelData.value || "")
                                            color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                        }
                                    }
                                }
                                Text {
                                    objectName: "welcomeBriefingScopeNote"
                                    visible: Boolean(welcomeBriefingCard.bc.scope_note_tr)
                                    Layout.fillWidth: true
                                    text: String(welcomeBriefingCard.bc.scope_note_tr || "")
                                    color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                            }
                        }
                        MessageBody {
                            visible: !modelData.briefingCard && !(messageColumn.showProgressStrip && !modelData.text) && (!(modelData.weather || []).length || messageColumn.hasStructuredWeather) && !(modelData.disks || []).length
                            plain: modelData.role === "user"
                            streaming: modelData.status === "Yanıtlanıyor"
                            message: modelData.shownText || modelData.text
                            messageIndex: messageRow.index
                            showSources: !!modelData.showSources && !(modelData.sourceSelection || []).length
                            explicitLinks: !!modelData.explicitLinks
                            verifiedSources: modelData.researchVerified ? (modelData.sources || []) : (modelData.sources || [])
                            activeVideoId: history.activeVideoId
                            onVideoPlayRequested: function(vid) {
                                history.activeVideoId = vid
                                if (typeof backend.setActiveVideoId === "function") backend.setActiveVideoId(vid)
                            }
                            onVideoStopRequested: function(vid) {
                                if (history.activeVideoId === vid) history.activeVideoId = ""
                                if (typeof backend.setActiveVideoId === "function") backend.setActiveVideoId("")
                            }
                        }
                        TaskProgressStrip {
                            objectName: "taskProgressStrip"
                            Layout.fillWidth: true
                            active: messageColumn.showProgressStrip
                            statusText: messageColumn.showProgressStrip ? (modelData.progressText || "") : ""
                            steps: messageColumn.showProgressStrip ? messageColumn.liveSteps : []
                            planned: messageColumn.feed !== null && messageColumn.feed.planned
                            elapsedSeconds: messageColumn.showProgressStrip && messageColumn.feed ? messageColumn.feed.elapsedSeconds : -1
                            cancellable: backend.busy
                            onCancelRequested: backend.cancelCurrentResponse()
                        }
                        Rectangle {
                            id: taskTransparencyCard
                            objectName: "taskTransparencyCard"
                            readonly property var ts: modelData.taskSummary || null
                            readonly property bool approvalCardActive: (
                                (!!backend.packages && backend.packages.active)
                                || (!!backend.agent && backend.agent.active)
                                || messageColumn.isAwaitingApprovalStatus
                            )
                            readonly property bool hasContent: !messageRow.isUser && !!ts && (
                                ((ts.completed_steps || []).length > 0)
                                || ((ts.remaining_steps || []).length > 0)
                                || ((ts.alternatives_tried || []).length > 0)
                                || !!ts.can_resume
                                || !!ts.has_side_effects
                            )
                            visible: hasContent && !approvalCardActive && modelData.status !== "Yanıtlanıyor" && modelData.status !== "Yanıt bekleniyor"
                            Layout.fillWidth: true
                            implicitHeight: visible ? (tsCol.implicitHeight + 20) : 0
                            radius: theme.radiusControl
                            color: theme.surfaceAlt
                            border.color: (ts && (ts.status === "interrupted" || ts.status === "partial")) ? theme.warning : theme.border
                            ColumnLayout {
                                id: tsCol
                                anchors.fill: parent; anchors.margins: 10
                                spacing: 6
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    Text {
                                        Layout.fillWidth: true
                                        text: (taskTransparencyCard.ts && taskTransparencyCard.ts.status_label_tr) ? String(taskTransparencyCard.ts.status_label_tr) : "Görev Özeti"
                                        textFormat: Text.PlainText
                                        color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold
                                    }
                                    StatusBadge {
                                        visible: !!(taskTransparencyCard.ts && taskTransparencyCard.ts.has_side_effects)
                                        text: "Gerçekleşen işlem korunur"
                                        tone: "warning"
                                    }
                                }
                                Text {
                                    visible: !!(taskTransparencyCard.ts && (taskTransparencyCard.ts.completed_steps || []).length > 0)
                                    Layout.fillWidth: true
                                    text: "Tamamlanan: " + ((taskTransparencyCard.ts && taskTransparencyCard.ts.completed_steps) ? taskTransparencyCard.ts.completed_steps.join(" · ") : "")
                                    textFormat: Text.PlainText; wrapMode: Text.WordWrap
                                    color: theme.success; font.pixelSize: 12
                                }
                                Text {
                                    visible: !!(taskTransparencyCard.ts && (taskTransparencyCard.ts.current_step || "").length > 0)
                                    Layout.fillWidth: true
                                    text: "Kaldığı aşama: " + String((taskTransparencyCard.ts && taskTransparencyCard.ts.current_step) || "")
                                    textFormat: Text.PlainText; wrapMode: Text.WordWrap
                                    color: theme.accentSoft; font.pixelSize: 12
                                }
                                Text {
                                    visible: !!(taskTransparencyCard.ts && (taskTransparencyCard.ts.remaining_steps || []).length > 0)
                                    Layout.fillWidth: true
                                    text: "Kalan: " + ((taskTransparencyCard.ts && taskTransparencyCard.ts.remaining_steps) ? taskTransparencyCard.ts.remaining_steps.join(" · ") : "")
                                    textFormat: Text.PlainText; wrapMode: Text.WordWrap
                                    color: theme.muted; font.pixelSize: 12
                                }
                                Text {
                                    visible: !!(taskTransparencyCard.ts && (taskTransparencyCard.ts.resume_hint || "").length > 0)
                                    Layout.fillWidth: true
                                    text: String((taskTransparencyCard.ts && taskTransparencyCard.ts.resume_hint) || "")
                                    textFormat: Text.PlainText; wrapMode: Text.WordWrap
                                    color: theme.muted; font.pixelSize: 12
                                }
                                RowLayout {
                                    visible: !!(taskTransparencyCard.ts && taskTransparencyCard.ts.can_resume)
                                    Layout.fillWidth: true
                                    spacing: 8
                                    ActionButton {
                                        objectName: "resumeCheckpointButton"
                                        compact: true; primary: true
                                        text: "Devam Et"
                                        enabled: !backend.busy
                                        onClicked: if (typeof backend.resumeTaskCheckpoint === "function") backend.resumeTaskCheckpoint(String((taskTransparencyCard.ts && taskTransparencyCard.ts.checkpoint_id) || ""))
                                    }
                                    ActionButton {
                                        objectName: "cancelCheckpointButton"
                                        compact: true; quiet: true
                                        text: "İptal Et"
                                        enabled: !backend.busy
                                        onClicked: if (typeof backend.cancelTaskCheckpoint === "function") backend.cancelTaskCheckpoint(String((taskTransparencyCard.ts && taskTransparencyCard.ts.checkpoint_id) || ""))
                                    }
                                    Item { Layout.fillWidth: true }
                                }
                            }
                        }
                        ColumnLayout {
                            id: taskFeedback
                            objectName: "taskFeedback"
                            Layout.fillWidth: true
                            readonly property var feedback: modelData.taskFeedback || ({})
                            readonly property var methods: (feedback.methods || []).filter(function(method) {
                                return method.reported !== true
                            })
                            readonly property bool canRate: !feedback.rating
                            readonly property bool canRetry: feedback.canRetry === true
                            property bool showMethods: false
                            property bool showNote: false

                            visible: !messageRow.isUser && !messageColumn.isResponding && !!modelData.text
                            spacing: 6

                            function submit(choice, method) {
                                backend.submitTaskFeedback(String(feedback.id), choice,
                                                           method ? String(method.kind) : "",
                                                           method ? String(method.id) : "")
                            }

                            Flow {
                                Layout.fillWidth: true
                                objectName: "taskFeedbackActions"
                                spacing: 6
                                ActionButton {
                                    glyph: "copy"; compact: true; quiet: true
                                    implicitWidth: 34; hint: "Yanıtı kopyala"; Accessible.name: hint
                                    onClicked: backend.copyChatMessage(messageRow.index)
                                }
                                ActionButton {
                                    objectName: "taskFeedbackRetry"
                                    visible: taskFeedback.canRetry
                                    glyph: "refresh"; compact: true; quiet: true
                                    implicitWidth: 34; hint: "Tekrar dene"; Accessible.name: hint
                                    enabled: !backend.busy
                                    onClicked: taskFeedback.submit("retry")
                                }
                                ActionButton {
                                    objectName: "taskFeedbackWrongMethod"
                                    visible: taskFeedback.methods.length > 0
                                    text: "Yanlış öğrendin"
                                    compact: true; quiet: true
                                    enabled: !backend.busy
                                    onClicked: {
                                        taskFeedback.showMethods = !taskFeedback.showMethods
                                        feedbackMethod.currentIndex = -1
                                    }
                                }
                            }
                            RowLayout {
                                visible: taskFeedback.showNote && taskFeedback.canRate
                                Layout.fillWidth: true
                                TextField {
                                    id: feedbackNote
                                    Layout.fillWidth: true
                                    Layout.minimumWidth: 0
                                    placeholderText: "Kısa açıklama (isteğe bağlı)"
                                    maximumLength: 240
                                }
                                ActionButton {
                                    text: "Kaydet"; compact: true; enabled: !backend.busy
                                    onClicked: {
                                        backend.submitTaskFeedback(String(taskFeedback.feedback.id), "wrong", "", "", feedbackNote.text)
                                        feedbackNote.clear()
                                        taskFeedback.showNote = false
                                    }
                                }
                            }
                            UiCombo {
                                id: feedbackMethod
                                objectName: "taskFeedbackMethod"
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                Layout.preferredWidth: 220
                                visible: taskFeedback.showMethods && taskFeedback.methods.length > 0
                                label: "Hatalı öğrenilmiş yöntemi seç"
                                model: taskFeedback.methods
                                textRole: "title"
                                currentIndex: -1
                                displayText: currentIndex >= 0 ? currentText : "Öğrenilmiş yöntemi seç"
                            }
                            ActionButton {
                                objectName: "taskFeedbackSendMethod"
                                visible: feedbackMethod.visible
                                enabled: !backend.busy && feedbackMethod.currentIndex >= 0
                                text: "Yöntemi bildir"
                                compact: true; quiet: true
                                onClicked: {
                                    taskFeedback.submit("wrong_method", taskFeedback.methods[feedbackMethod.currentIndex])
                                    taskFeedback.showMethods = false
                                    feedbackMethod.currentIndex = -1
                                }
                            }
                            Text {
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                visible: text.length > 0
                                text: String(taskFeedback.feedback.message || "")
                                color: theme.muted
                                textFormat: Text.PlainText
                                wrapMode: Text.WordWrap
                                font.pixelSize: theme.fontSmall
                            }
                        }
                        Loader {
                            Layout.fillWidth: true
                            Layout.maximumWidth: 760
                            readonly property var results: modelData.files || []
                            active: results.length > 0
                            visible: active
                            sourceComponent: FilePreviewCard { files: parent.results }
                        }
                        UiCheck { id: diagnosticDetails; objectName: "showDiagnosticDetails"; visible: !!modelData.details; text: "Detaylı analiz"; checked: false }
                        MessageBody { visible: !!modelData.details && diagnosticDetails.checked; message: modelData.details || "" }
                        Text { objectName: "searchProviderDetails"; visible: !!modelData.showSources && !!modelData.searchProvider; Layout.fillWidth: true; text: modelData.searchProvider ? "Arama/veri kaynağı: " + modelData.searchProvider + (modelData.searchWarning ? " · " + modelData.searchWarning : "") : ""; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText }
                        GridLayout {
                            Layout.fillWidth: true
                            visible: (modelData.images || []).length > 0
                            columns: (modelData.images || []).length > 1 && width > 620 ? 2 : 1
                            rowSpacing: 10; columnSpacing: 10
                            Repeater {
                                model: modelData.images || []
                                delegate: ImageCard {
                                    required property var modelData
                                    required property int index
                                    imageData: modelData
                                    galleryImages: messageRow.modelData.images || []
                                    galleryIndex: index
                                }
                            }
                        }
                        ColumnLayout {
                            id: sourcesSection
                            property bool expandedAll: false
                            readonly property var verifiedSources: backend.messageSources(modelData)
                            readonly property var allSources: modelData.showSources ? verifiedSources : []
                            readonly property var visibleSources: expandedAll ? allSources : allSources.slice(0, 6)
                            visible: verifiedSources.length > 0
                            Layout.fillWidth: true
                            spacing: 5
                            Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; visible: !!modelData.showSources }
                            RowLayout {
                                Layout.fillWidth: true
                                visible: !modelData.showSources && sourcesSection.verifiedSources.length > 0
                                ActionButton {
                                    objectName: "showSourcesChip"
                                    text: "Kaynaklar (" + sourcesSection.verifiedSources.length + ")"
                                    quiet: true
                                    implicitHeight: 24
                                    onClicked: backend.setSourcesVisible(messageRow.index, true)
                                }
                                Item { Layout.fillWidth: true }
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                visible: !!modelData.showSources && sourcesSection.allSources.length > 0
                                Text {
                                    text: "Kaynaklar (" + sourcesSection.allSources.length + ")"
                                    textFormat: Text.PlainText
                                    color: theme.accentSoft
                                    font.pixelSize: 12
                                    font.weight: Font.DemiBold
                                }
                                Item { Layout.fillWidth: true }
                                ActionButton {
                                    visible: sourcesSection.allSources.length > 6
                                    text: sourcesSection.expandedAll ? "Daha az göster" : ("Tümünü göster (+" + (sourcesSection.allSources.length - 6) + ")")
                                    quiet: true
                                    implicitHeight: 24
                                    onClicked: sourcesSection.expandedAll = !sourcesSection.expandedAll
                                }
                                ActionButton {
                                    objectName: "hideSourcesChip"
                                    text: "Gizle"
                                    quiet: true
                                    implicitHeight: 24
                                    onClicked: backend.setSourcesVisible(messageRow.index, false)
                                }
                            }
                            Repeater {
                                model: sourcesSection.visibleSources
                                delegate: ColumnLayout {
                                    required property var modelData
                                    required property int index
                                    Layout.fillWidth: true
                                    spacing: 2
                                    RowLayout {
                                        Layout.fillWidth: true
                                        ActionButton { objectName: "sourceLink"; text: "↗ [" + (index + 1) + "] " + (modelData.title || modelData.domain || modelData.url); quiet: true; Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.preferredWidth: 0; onClicked: backend.openSource(modelData.url) }
                                    }
                                    Text { objectName: "sourceDetails"; Layout.fillWidth: true; Layout.minimumWidth: 0; Layout.preferredWidth: 0; wrapMode: Text.WrapAnywhere; font.pixelSize: 12; color: theme.muted; textFormat: Text.PlainText; text: (modelData.domain ? modelData.domain + " · " : "") + modelData.url + (modelData.data_time ? "\nVeri zamanı: " + backend.displaySourceTime(modelData.data_time) : (modelData.published ? "\nYayın tarihi: " + backend.displaySourceTime(modelData.published) : "")) + (modelData.modified ? " · Güncelleme: " + backend.displaySourceTime(modelData.modified) : "") + (modelData.crawled ? " · Tarama: " + backend.displaySourceTime(modelData.crawled) : "") + (modelData.retrieved ? " · Erişim: " + backend.displaySourceTime(modelData.retrieved) : "") + (modelData.verification ? "\n" + modelData.verification : "") }
                                }
                            }
                        }
                    }
                }
            }
            // Floating return-to-latest button when user scrolls up to read earlier messages
            ActionButton {
                objectName: "scrollToLatestButton"
                visible: !history.followTail && history.count > 0 && history.contentHeight > history.height + 40
                anchors.right: parent.right
                anchors.bottom: parent.bottom
                anchors.rightMargin: 18
                anchors.bottomMargin: 10
                z: 5
                text: "En alta dön ↓"
                primary: true
                implicitHeight: 30
                onClicked: {
                    history.followTail = true
                    history.positionViewAtIndex(history.count - 1, ListView.End)
                }
            }
        }
        TaskActionCard { Layout.fillWidth: true }
        PackageReview { Layout.fillWidth: true }
        Notice {
            objectName: "attachmentErrorBanner"
            copyable: true
            Layout.fillWidth: true
            tone: "warning"
            text: backend.attachments.lastError
            dismissible: true
            visible: text.length > 0
            onDismissed: backend.attachments.dismissError()
        }
        Rectangle {
            objectName: "attachmentStrip"
            Layout.fillWidth: true
            visible: backend.attachments.pendingCount > 0 || backend.attachments.conversationCount > 0
            implicitHeight: attachmentStripCol.implicitHeight + 16
            radius: 14
            color: theme.surfaceAlt
            border.color: theme.border
            ColumnLayout {
                id: attachmentStripCol
                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                anchors.margins: 8
                spacing: 6
                Flow {
                    Layout.fillWidth: true
                    spacing: 6
                    visible: backend.attachments.pendingCount > 0
                    Repeater {
                        model: backend.attachments.pendingItems
                        delegate: Rectangle {
                            required property var modelData
                            objectName: "attachmentChip"
                            height: 36
                            width: Math.min(panel.width - 64, chipRow.implicitWidth + 16)
                            radius: 10
                            color: theme.inputBg
                            border.color: modelData.injectionDetected ? theme.warning : (modelData.status === "processing" ? theme.accentBorder : theme.border)
                            RowLayout {
                                id: chipRow
                                anchors.fill: parent
                                anchors.leftMargin: 8; anchors.rightMargin: 6
                                spacing: 7
                                Image {
                                    visible: (modelData.previewUrl || "").length > 0
                                    source: modelData.previewUrl || ""
                                    Layout.preferredWidth: 24; Layout.preferredHeight: 24
                                    fillMode: Image.PreserveAspectCrop
                                    cache: false
                                }
                                LineIcon {
                                    visible: (modelData.previewUrl || "").length === 0
                                    kind: "file"
                                    Layout.preferredWidth: 16; Layout.preferredHeight: 16
                                    ink: modelData.injectionDetected ? theme.warning : theme.accent
                                }
                                ColumnLayout {
                                    spacing: 0
                                    Text {
                                        text: modelData.filename || ""
                                        textFormat: Text.PlainText
                                        elide: Text.ElideMiddle
                                        Layout.maximumWidth: 180
                                        color: theme.text
                                        font.pixelSize: 12
                                        font.weight: Font.Medium
                                    }
                                    Text {
                                        text: (modelData.sizeLabel ? modelData.sizeLabel + " · " : "") + (modelData.statusLabel || "")
                                        textFormat: Text.PlainText
                                        color: modelData.injectionDetected ? theme.warning : theme.subtle
                                        font.pixelSize: 12
                                    }
                                }
                                Button {
                                    objectName: "removeAttachmentButton"
                                    implicitWidth: 22; implicitHeight: 22
                                    padding: 0
                                    background: Rectangle {
                                        radius: 6
                                        color: parent.hovered ? theme.dangerBg : "transparent"
                                    }
                                    contentItem: LineIcon {
                                        anchors.centerIn: parent
                                        width: 12; height: 12
                                        kind: "close"
                                        ink: parent.hovered ? theme.danger : theme.muted
                                    }
                                    ToolTip.visible: hovered
                                    ToolTip.text: "Eki kaldır"
                                    onClicked: backend.removeAttachment(modelData.id)
                                }
                            }
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    UiBusy {
                        visible: backend.attachments.processing
                        running: backend.attachments.processing
                        Layout.preferredWidth: 16; Layout.preferredHeight: 16
                    }
                    Text {
                        visible: backend.attachments.processing
                        text: "Dosya işleniyor…"
                        color: theme.muted
                        font.pixelSize: 12
                    }
                    ActionButton {
                        objectName: "cancelAttachmentsButton"
                        visible: backend.attachments.processing
                        text: "İptal"
                        quiet: true
                        implicitHeight: 24
                        onClicked: backend.cancelAttachments()
                    }
                    UiCheck {
                        objectName: "attachmentConsentCheck"
                        visible: !backend.attachments.processing
                        text: "Bu sohbette ekleri modele gönder"
                        checked: backend.attachments.externalConsent
                        onToggled: backend.setAttachmentConsent(checked)
                    }
                    Item { Layout.fillWidth: true }
                    Text {
                        visible: backend.attachments.conversationCount > 0 && backend.attachments.pendingCount === 0
                        text: "Bu sohbette " + backend.attachments.conversationCount + " ek bağlı"
                        color: theme.subtle
                        font.pixelSize: 12
                    }
                }
            }
        }
        Rectangle {
            id: composerFrame
            objectName: "composerFrame"
            readonly property real hostWindowHeight: panel.Window.window && panel.Window.window.height > 0
                ? panel.Window.window.height
                : panel.height
            readonly property real minComposerHeight: 66
            readonly property real maxComposerHeight: Math.max(minComposerHeight, Math.floor(hostWindowHeight * 0.40))
            readonly property real contentNeededHeight: Math.ceil(
                composer.contentHeight + composer.topPadding + composer.bottomPadding + 18
            )
            readonly property bool isOverflowing: contentNeededHeight > maxComposerHeight
            Layout.fillWidth: true
            Layout.minimumHeight: minComposerHeight
            Layout.maximumHeight: maxComposerHeight
            Layout.preferredHeight: Math.max(minComposerHeight, Math.min(maxComposerHeight, contentNeededHeight))
            implicitHeight: Layout.preferredHeight
            radius: 18
            color: theme.inputBg; border.color: composer.activeFocus ? theme.accent : theme.border
            RowLayout {
                anchors.fill: parent; anchors.margins: 9; spacing: 8
                Button {
                    id: attachButton
                    objectName: "attachFileButton"
                    Layout.alignment: Qt.AlignBottom
                    Layout.bottomMargin: 5
                    implicitWidth: 38; implicitHeight: 38
                    enabled: !backend.busy
                    background: Rectangle {
                        radius: 11
                        color: attachButton.down ? theme.navActiveTop : (attachButton.hovered ? theme.surfaceAlt : "transparent")
                        border.color: attachButton.hovered ? theme.accentBorder : theme.border
                    }
                    contentItem: Item {
                        LineIcon {
                            anchors.centerIn: parent
                            width: 18; height: 18
                            kind: "attach"
                            ink: attachButton.enabled ? (attachButton.hovered ? theme.accent : theme.textSecondary) : theme.subtle
                        }
                    }
                    ToolTip.visible: hovered
                    ToolTip.text: "Dosya veya görsel ekle (sürükle-bırak ve Ctrl+V desteklenir)"
                    onClicked: attachDialog.open()
                }
                UiScrollView {
                    id: composerScroll
                    objectName: "composerScrollView"
                    Layout.fillWidth: true; Layout.fillHeight: true
                    clip: true
                    rightPadding: composerFrame.isOverflowing ? 12 : 0
                    contentWidth: availableWidth
                    ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
                    ScrollBar.vertical.policy: composerFrame.isOverflowing ? ScrollBar.AlwaysOn : ScrollBar.AlwaysOff
                    function ensureCursorVisible() {
                        var flick = composerScroll.contentItem
                        if (!flick || flick.contentY === undefined)
                            return
                        var viewH = composerScroll.availableHeight
                        if (viewH <= 0)
                            return
                        var totalH = Math.max(flick.contentHeight || 0, composer.implicitHeight || 0)
                        var maxY = Math.max(0, totalH - viewH)
                        if (maxY <= 0 || composer.text.length === 0) {
                            if (flick.contentY !== 0)
                                flick.contentY = 0
                            return
                        }
                        var rect = composer.cursorRectangle
                        var top = rect.y - 6
                        var bottom = rect.y + rect.height + 6
                        if (top < flick.contentY) {
                            flick.contentY = Math.max(0, top)
                        } else if (bottom > flick.contentY + viewH) {
                            flick.contentY = Math.min(maxY, bottom - viewH)
                        } else if (flick.contentY > maxY) {
                            flick.contentY = maxY
                        }
                    }
                    Component.onCompleted: {
                        if (contentItem && contentItem.boundsBehavior !== undefined) {
                            contentItem.boundsBehavior = Flickable.StopAtBounds
                            contentItem.flickableDirection = Flickable.VerticalFlick
                        }
                    }
                    onAvailableHeightChanged: Qt.callLater(ensureCursorVisible)
                    onAvailableWidthChanged: Qt.callLater(ensureCursorVisible)
                    SettingArea {
                        id: composer; objectName: "messageComposer"
                        width: composerScroll.availableWidth
                        Accessible.name: "Mesaj yazma kutusu"
                        placeholderText: backend.attachments.pendingCount > 0 ? "Ekler hakkında bir soru yaz veya doğrudan gönder…" : "Yaver'e bir şey sor…"
                        placeholderTextColor: theme.subtle; color: theme.text; font.pixelSize: 13
                        wrapMode: TextEdit.Wrap; selectByMouse: true; selectByKeyboard: true
                        background: null
                        onCursorRectangleChanged: Qt.callLater(composerScroll.ensureCursorVisible)
                        onTextChanged: { backend.noteComposing(text); Qt.callLater(composerScroll.ensureCursorVisible) }
                        onActiveFocusChanged: if (activeFocus) Qt.callLater(composerScroll.ensureCursorVisible)
                        Keys.onPressed: function(event) {
                            if ((event.modifiers & Qt.ControlModifier) && event.key === Qt.Key_V) {
                                if (backend.pasteClipboardImage()) {
                                    event.accepted = true
                                    return
                                }
                            }
                        }
                        function handleEnterKey(event) {
                            if (event.modifiers & Qt.ShiftModifier) {
                                event.accepted = false
                                return
                            }
                            if (inputMethodComposing || (preeditText && preeditText.length > 0)) {
                                event.accepted = false
                                return
                            }
                            event.accepted = true
                            if (!backend.attachments.processing && backend.sendMessage(text))
                                text = ""
                        }
                        Keys.onReturnPressed: function(event) { handleEnterKey(event) }
                        Keys.onEnterPressed: function(event) { handleEnterKey(event) }
                    }
                }
                ActionButton {
                    Layout.alignment: Qt.AlignBottom
                    Layout.bottomMargin: 5
                    readonly property bool canChooseMonitor: backend.screenNeedsMonitorChoice && composer.text.trim().length > 0
                    readonly property bool canRedirect: backend.canRedirectTurn && composer.text.trim().length > 0
                    text: canRedirect ? "Yönlendir" : backend.busy && !canChooseMonitor ? "Yanıtı durdur" : "Gönder"
                    glyph: backend.busy && !canChooseMonitor && !canRedirect ? "" : "send"
                    accentFill: !backend.busy || canChooseMonitor || canRedirect
                    primary: !backend.busy || canChooseMonitor || canRedirect
                    enabled: backend.busy || (!backend.attachments.processing && (composer.text.trim().length > 0 || backend.attachments.pendingCount > 0))
                    objectName: "sendMessageButton"
                    hint: backend.busy && !canChooseMonitor && !canRedirect ? "Aktif yanıtı ve araç görevini iptal et" : ""
                    onClicked: {
                        if (backend.busy && !canChooseMonitor && !canRedirect) {
                            if (backend.voice.continuous) backend.cancelCurrentResponse()
                            else backend.cancelResponse()
                        }
                        else if (backend.sendMessage(composer.text)) composer.text = ""
                    }
                }
            }
        }
        RowLayout {
            Text { Layout.fillWidth: true; elide: Text.ElideRight; text: "↵ Gönder   ·   Shift + ↵ Yeni satır   ·   Dosya ekle / sürükle-bırak / Ctrl+V görsel"; color: theme.subtle; font.pixelSize: 12 }
            Text { visible: panel.width > 650; text: "Model çıktıları komut olarak çalıştırılmaz."; color: theme.subtle; font.pixelSize: 12 }
        }
    }
    DropArea {
        id: chatDropArea
        objectName: "chatDropArea"
        anchors.fill: parent
        keys: ["text/uri-list"]
        onDropped: function(drop) {
            if (drop.hasUrls) {
                backend.attachFiles(drop.urls)
                drop.acceptProposedAction()
            }
        }
        Rectangle {
            anchors.fill: parent
            anchors.margins: 8
            radius: 18
            visible: chatDropArea.containsDrag
            color: theme.dropVeil
            border.color: theme.accent
            border.width: 2
            ColumnLayout {
                anchors.centerIn: parent
                spacing: 8
                LineIcon { Layout.alignment: Qt.AlignHCenter; width: 32; height: 32; kind: "attach"; ink: theme.accent }
                Text {
                    Layout.alignment: Qt.AlignHCenter
                    text: "Dosyaları sohbete eklemek için bırak"
                    color: theme.text
                    font.pixelSize: 15
                    font.weight: Font.DemiBold
                }
                Text {
                    Layout.alignment: Qt.AlignHCenter
                    text: "PNG, JPEG, WebP, PDF, DOCX, metin, kod ve günlük dosyaları desteklenir"
                    color: theme.muted
                    font.pixelSize: 12
                }
            }
        }
    }
}

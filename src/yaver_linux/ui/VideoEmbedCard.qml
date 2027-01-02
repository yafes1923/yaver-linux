import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: card
    objectName: "videoEmbedCard"
    Theme { id: theme }
    required property var videoData

    // Single-active-video coordination (bound from MessageBody / ChatPanel / controller)
    property string activeVideoId: ""
    signal playRequested(string videoId)
    signal stopRequested(string videoId)

    // NEVER autoplay: always starts closed in lightweight cover mode.
    property bool playing: false
    property bool webEngineFailed: false
    property string embedError: ""
    property string externalNavNotice: ""
    property string resolvedThumb: ""

    readonly property string videoId: (videoData && videoData.videoId) ? String(videoData.videoId) : "vid_default"
    readonly property string title: (videoData && videoData.title) ? String(videoData.title) : "Video"
    readonly property string channel: (videoData && videoData.channel) ? String(videoData.channel) : ""
    readonly property string duration: (videoData && videoData.duration) ? String(videoData.duration) : ""
    readonly property string langCode: (videoData && videoData.lang) ? String(videoData.lang) : ""
    readonly property string langLabel: (videoData && videoData.langLabel) ? String(videoData.langLabel) : ""
    readonly property string requestedLang: (videoData && videoData.requestedLang) ? String(videoData.requestedLang) : ""
    readonly property bool languageVerified: Boolean(videoData && videoData.languageVerified)
    readonly property string providerLabel: (videoData && videoData.providerLabel) ? String(videoData.providerLabel) : "Harici Video"
    readonly property string sourceUrl: (videoData && (videoData.sourceUrl || videoData.url)) ? String(videoData.sourceUrl || videoData.url) : ""
    readonly property string embedUrl: (videoData && videoData.embedUrl) ? String(videoData.embedUrl) : ""
    readonly property bool embedAllowed: Boolean(videoData && videoData.embedAllowed && embedUrl.length > 0)
    readonly property string rawThumb: (videoData && videoData.thumbnailUrl) ? String(videoData.thumbnailUrl) : ""
    readonly property string backendActiveId: (typeof backend !== "undefined" && backend && backend.activeVideoId !== undefined)
        ? String(backend.activeVideoId || "") : ""
    readonly property string coordinatedActiveId: activeVideoId.length > 0 ? activeVideoId : backendActiveId
    readonly property bool showLanguageMismatchWarning: requestedLang === "tr" && (langCode !== "tr" || !languageVerified)

    Layout.fillWidth: true
    Layout.maximumWidth: 680
    implicitHeight: mainCol.implicitHeight + 22
    radius: theme.radius
    color: theme.surfaceAlt
    border.color: playing ? theme.accent : theme.border

    function startPlayback() {
        if (!embedAllowed || webEngineFailed) return
        embedError = ""
        externalNavNotice = ""
        if (typeof backend !== "undefined" && backend && typeof backend.startVideoPlayback === "function") {
            var started = backend.startVideoPlayback(videoId, embedUrl, title, sourceUrl)
            if (!started) {
                if (embedError.length === 0) {
                    embedError = "Gömülü oynatıcı başlatılamadı. Tarayıcıda açabilirsiniz."
                }
                playing = false
                return
            }
            playing = true
            playRequested(videoId)
            return
        }
        playing = true
        playRequested(videoId)
        if (typeof backend !== "undefined" && backend && typeof backend.setActiveVideoId === "function") {
            backend.setActiveVideoId(videoId)
        }
    }

    function stopPlayback() {
        if (!playing) return
        playing = false
        stopRequested(videoId)
        if (typeof backend !== "undefined" && backend && typeof backend.stopVideoPlayback === "function") {
            backend.stopVideoPlayback(videoId)
        } else if (typeof backend !== "undefined" && backend && typeof backend.setActiveVideoId === "function"
                && backend.activeVideoId === videoId) {
            backend.setActiveVideoId("")
        }
    }

    function openInBrowser() {
        if (sourceUrl.length > 0 && typeof backend !== "undefined" && backend) {
            backend.openSource(sourceUrl)
        }
    }

    function resolveThumbnail() {
        resolvedThumb = ""
        if (!rawThumb) return
        if (rawThumb.indexOf("file://") === 0 || rawThumb.indexOf("data:image/") === 0) {
            resolvedThumb = rawThumb
            return
        }
        if (typeof backend !== "undefined" && backend && backend.images) {
            var res = backend.images.resolve(rawThumb, "vid_" + videoId)
            if (res && res.data) resolvedThumb = res.data
        }
    }

    // Enforce single active video playback across all cards & sync with isolated player exit
    onCoordinatedActiveIdChanged: {
        if (playing && coordinatedActiveId !== videoId) {
            playing = false
        }
    }
    onVisibleChanged: {
        if (!visible && playing) stopPlayback()
    }
    Component.onCompleted: resolveThumbnail()
    Component.onDestruction: {
        if (playing) stopPlayback()
        playing = false
    }

    Connections {
        target: (typeof backend !== "undefined" && backend && backend.images) ? backend.images : null
        function onReady(url, result) {
            if (url === card.rawThumb && result && result.data) card.resolvedThumb = result.data
        }
    }

    Connections {
        target: (typeof backend !== "undefined" && backend) ? backend : null
        ignoreUnknownSignals: true
        function onVideoPlaybackError(vid, message) {
            if (String(vid || "") === card.videoId) {
                card.embedError = String(message || "Gömülü oynatıcı hatası. Tarayıcıda açabilirsiniz.")
                card.playing = false
            }
        }
        function onVideoPlaybackNotice(vid, message) {
            if (String(vid || "") === card.videoId) {
                card.externalNavNotice = String(message || "")
            }
        }
        function onVideoPlaybackClosed(vid) {
            if (String(vid || "") === card.videoId && card.playing) {
                card.playing = false
            }
        }
    }

    ColumnLayout {
        id: mainCol
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: 11
        spacing: 8

        // 16:9 Stage: Lightweight Cover OR Lazy Sandboxed WebEngineView
        Rectangle {
            id: stage
            objectName: "videoStage"
            Layout.fillWidth: true
            Layout.maximumWidth: 400  // the title and the play button stay in view below the picture
            readonly property real stageWidth: width > 0 ? width : Math.max(280, Math.min(658, (card.width > 0 ? card.width - 22 : 480)))
            implicitHeight: Math.max(160, Math.min(380, Math.round(stageWidth * 9 / 16)))
            Layout.preferredHeight: implicitHeight
            radius: theme.radiusControl
            color: theme.inputBg
            border.width: 1
            border.color: theme.borderSubtle
            clip: true

            // Closed Cover View (default, zero Chromium RAM)
            Item {
                anchors.fill: parent
                visible: !card.playing

                Image {
                    anchors.fill: parent
                    visible: card.resolvedThumb.length > 0
                    source: card.resolvedThumb
                    fillMode: Image.PreserveAspectCrop
                    asynchronous: true
                    cache: false
                    sourceSize.width: 640
                    sourceSize.height: 360
                }

                // Subtle dark gradient veil for contrast over thumbnail
                Rectangle {
                    anchors.fill: parent
                    color: card.resolvedThumb.length > 0 ? "#55000000" : "transparent"
                }

                // Center Play button (only when embedAllowed and WebEngine available)
                Rectangle {
                    id: centerPlayBtn
                    objectName: "videoCoverPlayButton"
                    anchors.centerIn: parent
                    width: 64; height: 64; radius: 32
                    visible: card.embedAllowed && !card.webEngineFailed
                    color: coverPlayMouse.containsMouse ? theme.accent : Qt.rgba(theme.background.r, theme.background.g, theme.background.b, 0.82)
                    border.width: 2
                    border.color: theme.accent
                    LineIcon {
                        anchors.centerIn: parent
                        anchors.horizontalCenterOffset: 2
                        width: 26; height: 26
                        kind: "play"
                        ink: coverPlayMouse.containsMouse ? theme.accentTextOn : theme.accent
                    }
                    MouseArea {
                        id: coverPlayMouse
                        anchors.fill: parent
                        hoverEnabled: true
                        cursorShape: Qt.PointingHandCursor
                        onClicked: card.startPlayback()
                    }
                }

                // External-only indicator when embed is not allowed or WebEngine unavailable
                ColumnLayout {
                    anchors.centerIn: parent
                    width: parent.width - 32
                    visible: !card.embedAllowed || card.webEngineFailed
                    spacing: 6
                    LineIcon {
                        Layout.alignment: Qt.AlignHCenter
                        width: 28; height: 28
                        kind: "globe"
                        ink: theme.accentSoft
                    }
                    Text {
                        Layout.fillWidth: true
                        horizontalAlignment: Text.AlignHCenter
                        text: card.webEngineFailed
                            ? "Gömülü oynatıcı bu ortamda başlatılamadı. Tarayıcıda açabilirsiniz."
                            : "Bu kaynak gömülü oynatmaya izinli değil; tarayıcıda güvenle açabilirsiniz."
                        textFormat: Text.PlainText
                        color: theme.textSecondary
                        font.pixelSize: 12
                        wrapMode: Text.WordWrap
                    }
                }

                // Top-left provider pill
                Rectangle {
                    anchors.left: parent.left; anchors.top: parent.top
                    anchors.margins: 8
                    radius: 5
                    color: Qt.rgba(theme.background.r, theme.background.g, theme.background.b, 0.85)
                    border.color: theme.border
                    implicitWidth: provTxt.implicitWidth + 10
                    implicitHeight: 20
                    Text {
                        id: provTxt
                        anchors.centerIn: parent
                        text: card.providerLabel
                        textFormat: Text.PlainText
                        color: theme.text
                        font.pixelSize: 12
                        font.weight: Font.Medium
                    }
                }

                // Bottom-right duration pill
                Rectangle {
                    visible: card.duration.length > 0
                    anchors.right: parent.right; anchors.bottom: parent.bottom
                    anchors.margins: 8
                    radius: 5
                    color: Qt.rgba(theme.background.r, theme.background.g, theme.background.b, 0.88)
                    implicitWidth: durTxt.implicitWidth + 10
                    implicitHeight: 20
                    Text {
                        id: durTxt
                        anchors.centerIn: parent
                        text: card.duration
                        textFormat: Text.PlainText
                        color: theme.text
                        font.family: "monospace"
                        font.pixelSize: 12
                        font.weight: Font.DemiBold
                    }
                }
            }

            // Active Isolated Player Stage Overlay (Chromium runs in an ephemeral isolated
            // subprocess that exits completely when closed, releasing 100% of its RAM).
            Item {
                id: isolatedPlayingOverlay
                objectName: "videoIsolatedPlayingOverlay"
                anchors.fill: parent
                visible: card.playing

                Image {
                    anchors.fill: parent
                    visible: card.resolvedThumb.length > 0
                    source: card.resolvedThumb
                    fillMode: Image.PreserveAspectCrop
                    asynchronous: true
                    cache: false
                    opacity: 0.25
                    sourceSize.width: 640
                    sourceSize.height: 360
                }

                Rectangle {
                    anchors.fill: parent
                    color: "#B80B0B0D"
                }

                ColumnLayout {
                    anchors.centerIn: parent
                    width: parent.width - 36
                    spacing: 8

                    Rectangle {
                        Layout.alignment: Qt.AlignHCenter
                        width: 48; height: 48; radius: 24
                        color: Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.18)
                        border.width: 1.5
                        border.color: theme.accent
                        LineIcon {
                            anchors.centerIn: parent
                            anchors.horizontalCenterOffset: 1
                            width: 22; height: 22
                            kind: "play"
                            ink: theme.accent
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        horizontalAlignment: Text.AlignHCenter
                        text: "İzole gizli oynatıcıda oynatılıyor"
                        textFormat: Text.PlainText
                        color: theme.text
                        font.pixelSize: 13
                        font.weight: Font.DemiBold
                    }

                    Text {
                        Layout.fillWidth: true
                        horizontalAlignment: Text.AlignHCenter
                        text: "Kapatıldığında oynatıcı süreci ve belleği tamamen serbest bırakılır."
                        textFormat: Text.PlainText
                        color: theme.textSecondary
                        font.pixelSize: 12
                        wrapMode: Text.WordWrap
                    }
                }
            }

            // Kept inactive by design: in-process QtWebEngine is never instantiated so main RAM stays flat.
            Loader {
                id: playerLoader
                objectName: "videoWebEngineLoader"
                anchors.fill: parent
                active: false
            }
        }

        // Metadata Row: Title + Channel + Language Badge
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                Text {
                    objectName: "videoTitle"
                    Layout.fillWidth: true
                    text: card.title
                    textFormat: Text.PlainText
                    color: theme.text
                    font.pixelSize: 15
                    font.weight: Font.DemiBold
                    wrapMode: Text.WordWrap
                    maximumLineCount: 2
                    elide: Text.ElideRight
                }
                Text {
                    objectName: "videoMetaSubtitle"
                    visible: card.channel.length > 0 || card.duration.length > 0 || Boolean(card.videoData && card.videoData.published)
                    Layout.fillWidth: true
                    text: [
                        card.channel,
                        card.duration,
                        (card.videoData && card.videoData.published) ? String(card.videoData.published) : ""
                    ].filter(Boolean).join(" · ")
                    textFormat: Text.PlainText
                    color: theme.muted
                    font.pixelSize: 12
                    elide: Text.ElideRight
                }
            }
            Rectangle {
                visible: card.langLabel.length > 0
                radius: 5
                color: theme.raised
                border.color: card.languageVerified ? theme.success : theme.border
                implicitWidth: langPill.implicitWidth + 10
                implicitHeight: 20
                Text {
                    id: langPill
                    anchors.centerIn: parent
                    text: card.langLabel + (card.languageVerified ? " ✓" : "")
                    textFormat: Text.PlainText
                    color: card.languageVerified ? theme.success : theme.textSecondary
                    font.pixelSize: 12
                    font.weight: Font.Medium
                }
            }
        }

        // Gentle warning if Turkish was requested but language is not verified Turkish
        Text {
            visible: card.showLanguageMismatchWarning
            Layout.fillWidth: true
            text: "Not: Bu videonun Türkçe ses/dil uyumu kaynak meta verisiyle kesin doğrulanmadı."
            textFormat: Text.PlainText
            color: theme.warning
            font.pixelSize: 12
            wrapMode: Text.WordWrap
        }

        // Embed restriction / external navigation notice
        Text {
            objectName: "videoEmbedNotice"
            visible: card.embedError.length > 0 || card.externalNavNotice.length > 0
            Layout.fillWidth: true
            text: card.embedError.length > 0 ? card.embedError : card.externalNavNotice
            textFormat: Text.PlainText
            color: card.embedError.length > 0 ? theme.warning : theme.muted
            font.pixelSize: 12
            wrapMode: Text.WordWrap
        }

        // Action Bar
        Flow {
            Layout.fillWidth: true
            spacing: 8
            ActionButton {
                objectName: "videoTogglePlayButton"
                visible: card.embedAllowed && !card.webEngineFailed
                text: card.playing ? "Oynatıcıyı Kapat" : "Oynat"
                glyph: card.playing ? "close" : "play"
                primary: !card.playing
                compact: true
                onClicked: card.playing ? card.stopPlayback() : card.startPlayback()
            }
            ActionButton {
                objectName: "videoOpenBrowserButton"
                visible: card.sourceUrl.length > 0
                text: "Tarayıcıda Aç"
                primary: !card.embedAllowed || card.webEngineFailed || card.embedError.length > 0
                quiet: card.embedAllowed && !card.webEngineFailed && card.embedError.length === 0
                compact: true
                onClicked: card.openInBrowser()
            }
            Text {
                visible: card.playing
                height: 30
                verticalAlignment: Text.AlignVCenter
                text: "Gizli Oturum"
                textFormat: Text.PlainText
                color: theme.subtle
                font.pixelSize: 12
            }
        }
    }
}

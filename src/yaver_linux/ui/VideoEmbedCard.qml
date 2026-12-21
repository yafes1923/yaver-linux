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
        if (typeof backend !== "undefined" && backend && typeof backend.setActiveVideoId === "function"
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

    // Enforce single active video playback across all cards
    onCoordinatedActiveIdChanged: {
        if (playing && coordinatedActiveId.length > 0 && coordinatedActiveId !== videoId) {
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
        target: (typeof backend !== "undefined" && backend) ? backend.images : null
        function onReady(url, result) {
            if (url === card.rawThumb && result && result.data) card.resolvedThumb = result.data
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
                visible: !playerLoader.active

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
                        font.pixelSize: 10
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
                        font.pixelSize: 10
                        font.weight: Font.DemiBold
                    }
                }
            }

            // Lazy Sandboxed WebEngine Player (instantiated ONLY when user clicks Play)
            Loader {
                id: playerLoader
                objectName: "videoWebEngineLoader"
                anchors.fill: parent
                active: card.playing && card.embedAllowed && !card.webEngineFailed && card.visible
                sourceComponent: Item {
                    id: playerHost
                    property var webView: null
                    property bool loaded: false
                    property bool htmlAcceptedOnce: false

                    function isAllowedEmbedNavigation(rawUrl) {
                        var u = String(rawUrl || "")
                        if (u === "about:blank" || u === "https://yaver-linux.local/" || u === "https://yaver-linux.local") return true
                        if (u.indexOf("https://") !== 0) return false
                        var rest = u.slice(8)
                        var slash = rest.indexOf("/")
                        var host = (slash >= 0 ? rest.slice(0, slash) : rest).toLowerCase()
                        var path = slash >= 0 ? rest.slice(slash) : "/"
                        if ((host === "www.youtube-nocookie.com" || host === "youtube-nocookie.com"
                                || host === "www.youtube.com" || host === "youtube.com")
                                && path.indexOf("/embed/") === 0) {
                            return true
                        }
                        if (host === "player.vimeo.com" && path.indexOf("/video/") === 0) {
                            return true
                        }
                        if (host === "embed.ted.com" && path.indexOf("/talks/") === 0) {
                            return true
                        }
                        return false
                    }

                    function escapeAttr(s) {
                        return String(s || "")
                            .replace(/&/g, "&amp;")
                            .replace(/"/g, "&quot;")
                            .replace(/</g, "&lt;")
                            .replace(/>/g, "&gt;")
                    }

                    Component.onCompleted: {
                        // Hardcoded, strictly isolated off-the-record WebEngineView.
                        // ZERO QWebChannel, ZERO user string interpolation into QML source.
                        var sandboxedQml = ""
                            + "import QtQuick\n"
                            + "import QtWebEngine\n"
                            + "WebEngineView {\n"
                            + "    anchors.fill: parent\n"
                            + "    backgroundColor: '#0B0B0B'\n"
                            + "    profile: WebEngineProfile {\n"
                            + "        offTheRecord: true\n"
                            + "        httpCacheType: WebEngineProfile.MemoryHttpCache\n"
                            + "        persistentCookiesPolicy: WebEngineProfile.NoPersistentCookies\n"
                            + "    }\n"
                            + "    settings.localContentCanAccessFileUrls: false\n"
                            + "    settings.localContentCanAccessRemoteUrls: false\n"
                            + "    settings.localStorageEnabled: false\n"
                            + "    settings.playbackRequiresUserGesture: true\n"
                            + "    settings.allowRunningInsecureContent: false\n"
                            + "    settings.javascriptCanOpenWindows: false\n"
                            + "    settings.javascriptCanAccessClipboard: false\n"
                            + "    settings.pluginsEnabled: false\n"
                            + "}\n"
                        try {
                            var view = Qt.createQmlObject(sandboxedQml, playerHost, "YaverSandboxedVideoView")
                            view.navigationRequested.connect(function(request) {
                                var reqUrl = String(request.url || "")
                                if (!playerHost.htmlAcceptedOnce && reqUrl.indexOf("data:text/html") === 0) {
                                    playerHost.htmlAcceptedOnce = true
                                    return
                                }
                                if (!playerHost.isAllowedEmbedNavigation(reqUrl)) {
                                    request.action = 255 // WebEngineNavigationRequest.IgnoreRequest
                                    card.externalNavNotice = "Harici sayfa gömülü oynatıcıda engellendi. Videoyu tarayıcıda açabilirsiniz."
                                }
                            })
                            view.newWindowRequested.connect(function(request) {
                                card.externalNavNotice = "Yeni pencere isteği engellendi. Tarayıcıda Aç düğmesini kullanabilirsiniz."
                            })
                            view.loadingChanged.connect(function(loadRequest) {
                                // WebEngineLoadingInfo.LoadSucceededStatus === 2, LoadFailedStatus === 3
                                if (loadRequest.status === 2) {
                                    playerHost.loaded = true
                                } else if (loadRequest.status === 3) {
                                    card.embedError = "Video gömülü oynatıcıda yüklenemedi (gömme kısıtlaması veya hata 150/153 olabilir). Tarayıcıda açabilirsiniz."
                                }
                            })
                            if (playerHost.isAllowedEmbedNavigation(card.embedUrl) && card.embedUrl.indexOf("https://") === 0) {
                                var safeSrc = playerHost.escapeAttr(card.embedUrl)
                                var wrapperHtml = "<!doctype html><html><head><meta charset='utf-8'>"
                                    + "<meta name='referrer' content='strict-origin-when-cross-origin'>"
                                    + "<style>html,body{margin:0;padding:0;width:100%;height:100%;background:#0B0B0B;overflow:hidden;}"
                                    + "iframe{border:0;width:100%;height:100%;display:block;}</style></head><body>"
                                    + "<iframe src=\"" + safeSrc + "\" referrerpolicy=\"strict-origin-when-cross-origin\" "
                                    + "allow=\"encrypted-media; picture-in-picture; fullscreen\" allowfullscreen></iframe>"
                                    + "</body></html>"
                                view.loadHtml(wrapperHtml, "https://yaver-linux.local/")
                            } else {
                                card.embedError = "Bu video adresi gömülü oynatma izin listesinde değil. Tarayıcıda açabilirsiniz."
                            }
                            playerHost.webView = view
                        } catch (err) {
                            card.webEngineFailed = true
                            card.embedError = "Gömülü oynatıcı yüklenemedi; tarayıcıda açabilirsiniz."
                            card.playing = false
                        }
                    }

                    Component.onDestruction: {
                        if (webView) {
                            try {
                                webView.stop()
                                webView.url = "about:blank"
                                webView.destroy()
                            } catch (e) {}
                            webView = null
                        }
                    }
                }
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
                    font.pixelSize: 14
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
                    font.pixelSize: 11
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
                    font.pixelSize: 10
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
            font.pixelSize: 11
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
            font.pixelSize: 11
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
                font.pixelSize: 10
            }
        }
    }
}

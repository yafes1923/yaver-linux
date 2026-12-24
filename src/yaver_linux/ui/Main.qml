import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

ApplicationWindow {
    id: window
    Theme { id: theme }
    flags: Qt.Window | Qt.FramelessWindowHint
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
    property bool _wasMaximizedBeforeFullscreen: false
    readonly property bool isMaximized: window.visibility === Window.Maximized
        || ((window.windowStates & Qt.WindowMaximized) !== 0
            && window.visibility !== Window.Hidden
            && window.visibility !== Window.Minimized)
    readonly property int settingsIndex: pageIndex("settings")
    // Stable page identities: tests and navigation use keys, never numeric positions.
    readonly property var pageKeys: ["overview", "yaver", "health", "security", "automation", "learning", "software", "hardware", "logs", "settings", "knowledge"]
    property var sections: ["Genel Bakış", "Yaver", "Sistem Sağlığı", "Güvenlik", "Görevler", "Öğrenme Merkezi", "Yazılım Bilgileri", "Donanım Bilgileri", "Geçmiş", "Ayarlar", "Bilgi Merkezi"]
    readonly property var navigationItems: [
        { key: "overview", glyph: "home" },
        { key: "yaver", glyph: "mic" },
        { key: "health", glyph: "chip", title: "Bilgisayarım" },
        { key: "security", glyph: "shield" },
        { key: "automation", glyph: "tasks" },
        { key: "learning", glyph: "bulb" },
        { key: "knowledge", glyph: "search" },
        { key: "logs", glyph: "logs" },
        { key: "settings", glyph: "settings" }
    ]
    readonly property var computerPages: ["health", "hardware", "software"]
    readonly property bool computerPageActive: computerPages.indexOf(pageKeys[page]) >= 0

    function pageIndex(key) { return pageKeys.indexOf(key) }
    function openPage(key) { var i = pageIndex(key); if (i >= 0) page = i }
    function openSettings(category) {
        _pendingSettingsCategory = category
        page = settingsIndex
        if (settingsPageLoader.item) {
            _pendingSettingsCategory = -1
            settingsPageLoader.item.currentCategory = category
        }
    }
    function togglePalette() {
        var palette = paletteLoader.item
        if (palette && palette.opened) { palette.close(); return }
        if (_popupHasFocus()) return
        paletteLoader.active = true
        paletteLoader.item.pages = pageKeys.map(function(key, i) {
            return { key: key, title: sections[i], words: key === "health" ? "Bilgisayarım" : "" }  // its name in the side bar
        })
        paletteLoader.item.open()
    }
    // The keyboard is in a popup, such as an approval dialog
    function _popupHasFocus() {
        for (var it = window.activeFocusItem; it; it = it.parent) if (it === Overlay.overlay) return true
        return false
    }
    function toggleYaverFullscreen() {
        if (!yaverFullscreen) {
            _wasMaximizedBeforeFullscreen = window.isMaximized
            yaverFullscreen = true
            window.showFullScreen()
        } else {
            var restoreMax = _wasMaximizedBeforeFullscreen
            _wasMaximizedBeforeFullscreen = false
            yaverFullscreen = false
            window.showNormal()
            if (restoreMax) Qt.callLater(function() { window.showMaximized() })
        }
    }
    property string _pendingSecurityIssue: ""
    property string _pendingHealthIssue: ""
    property int _pendingSettingsCategory: -1
    property var _visitedPages: ({})
    property bool _trayUnloaded: false

    function _markPageVisited(idx) {
        if (idx <= 0) return
        if (_visitedPages && _visitedPages[idx]) return
        var copy = Object.assign({}, _visitedPages || {})
        copy[idx] = true
        _visitedPages = copy
    }

    function _isPageActive(idx) {
        if (_trayUnloaded) return false
        return window.page === idx || Boolean(_visitedPages && _visitedPages[idx])
    }

    // A page that has not been looked at for ten minutes gives its memory back and is built again when it is opened. Its tab and
    // scroll position return with it; a page with something typed into it stays.
    property int pageKeepMs: 600000
    property int _shownPage: 0
    property var _pageLeftAt: ({})
    property var _pageStates: ({})

    function _pageLoader(idx) {
        return [null, null, healthPageLoader, securityPageLoader, automationPageLoader, learningPageLoader, softwarePageLoader,
                hardwarePageLoader, logsPageLoader, settingsPageLoader][idx] || (idx === pageIndex("knowledge") ? knowledgePageLoader : null)
    }
    function _eachItem(item, visit) {
        visit(item)
        for (var i = 0; i < item.children.length; ++i) _eachItem(item.children[i], visit)
    }
    function _releaseUnusedPages() {
        var now = Date.now(), kept = Object.assign({}, _visitedPages), released = 0
        for (var key in _visitedPages) {
            var idx = Number(key), loader = _pageLoader(idx)
            if (idx === page || !loader || !loader.item || !_pageLeftAt[idx] || now - _pageLeftAt[idx] < pageKeepMs) continue
            var typed = false, scrolls = [], tabs = ({})
            _eachItem(loader.item, function(it) {
                if (it.canUndo === true) typed = true
                if (it.flickableDirection !== undefined) scrolls.push(it.contentY)
            })
            if (typed) continue
            var names = ["currentCategory", "tab", "activeTab"]
            for (var n = 0; n < names.length; ++n)
                if (loader.item[names[n]] !== undefined) tabs[names[n]] = loader.item[names[n]]
            _pageStates[idx] = { tabs: tabs, scrolls: scrolls }
            delete kept[idx]
            released += 1
        }
        if (released === 0) return
        _visitedPages = kept
        Qt.callLater(backend.releaseClosedPages)
    }
    function _restorePage(idx) {
        var state = _pageStates[idx], loader = _pageLoader(idx)
        if (!state || !loader || !loader.item) return
        delete _pageStates[idx]
        // A page opened for one card or category keeps that; only what is still at its beginning is set back.
        for (var name in state.tabs) if (loader.item[name] === 0) loader.item[name] = state.tabs[name]
        scrollBack.scrolls = state.scrolls; scrollBack.target = loader.item; scrollBack.restart()
    }
    Timer {
        id: scrollBack
        property var target: null
        property var scrolls: []
        interval: 60
        onTriggered: {
            var at = 0, wanted = scrolls
            if (target) window._eachItem(target, function(it) {
                if (it.flickableDirection === undefined) return
                var y = wanted[at++] || 0
                if (y > 0 && it.contentY === 0) it.contentY = Math.min(y, Math.max(0, it.contentHeight - it.height))
            })
            target = null
        }
    }
    Timer { interval: 60000; repeat: true; running: window.visible; onTriggered: window._releaseUnusedPages() }

    onVisibilityChanged: {
        if (window.visibility === Window.Hidden) {
            _trayUnloaded = true
            _visitedPages = ({})
        } else if (_trayUnloaded) {
            _trayUnloaded = false
            _markPageVisited(window.page)
        }
    }

    onPageChanged: {
        if (pageKeys[page] !== "yaver" && yaverFullscreen) {
            var restoreMax = _wasMaximizedBeforeFullscreen
            _wasMaximizedBeforeFullscreen = false
            yaverFullscreen = false
            window.showNormal()
            if (restoreMax) Qt.callLater(function() { window.showMaximized() })
        }
        _trayUnloaded = false
        _pageLeftAt[_shownPage] = Date.now()
        _shownPage = page
        _markPageVisited(window.page)
        if (_pageStates[page]) Qt.callLater(_restorePage, page)
        var pk = pageKeys[page] || "overview"
        if (typeof backend.updateAppContextState === "function") {
            backend.updateAppContextState(pk === "overview" ? "chat" : pk, "", "", "")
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

    // Ctrl+K: go to a page or a settings section by name. Built at the first use; an open dialog keeps the keyboard.
    Shortcut {
        objectName: "commandPaletteShortcut"; sequence: "Ctrl+K"; context: Qt.ApplicationShortcut
        enabled: !window.yaverFullscreen
        onActivated: window.togglePalette()
    }
    Loader { id: paletteLoader; active: false; source: active ? "CommandPalette.qml" : "" }
    Connections {
        target: paletteLoader.item
        function onPageChosen(key) { window.openPage(key) }
        function onSettingsChosen(category) { window.openSettings(category) }
    }

    // Integrated theme-matched Wayland-native titlebar (black in dark theme, warm light in light theme)
    Rectangle {
        id: customTitleBar
        objectName: "customTitleBar"
        visible: !window.yaverFullscreen
        anchors.top: parent.top
        anchors.left: parent.left
        anchors.right: parent.right
        height: visible ? 30 : 0
        z: 50
        color: theme.titleBarBg
        Rectangle {
            anchors.left: parent.left; anchors.right: parent.right; anchors.bottom: parent.bottom
            // Yaver's light: the one line that shows on every page, even with the side bar closed, that it is at work or needs you.
            objectName: "activityLight"
            readonly property bool lit: activityLine.shown
            height: lit ? 2 : 1; color: lit ? backend.activity.color : theme.borderSubtle
            Behavior on color { ColorAnimation { duration: theme.motion } }
        }

        // Native Wayland window drag & double-click maximize/restore area
        MouseArea {
            id: titleDragArea
            objectName: "titleDragArea"
            anchors.left: parent.left
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            anchors.right: windowControlsRow.left
            anchors.rightMargin: window.isMaximized ? 0 : 2
            z: 1
            acceptedButtons: Qt.LeftButton
            onPressed: function(mouse) {
                if (mouse.button === Qt.LeftButton && window.startSystemMove) {
                    window.startSystemMove()
                }
            }
            onDoubleClicked: {
                if (window.isMaximized) window.showNormal()
                else window.showMaximized()
            }
        }

        RowLayout {
            anchors.left: parent.left
            anchors.leftMargin: 10
            anchors.right: windowControlsRow.left
            anchors.rightMargin: 8
            anchors.verticalCenter: parent.verticalCenter
            z: 1
            spacing: 7

            Image {
                objectName: "titleBarLogo"
                Layout.preferredWidth: 18
                Layout.preferredHeight: 18
                source: Qt.resolvedUrl("../assets/yaver-linux.png")
                sourceSize.width: 36
                sourceSize.height: 36
                fillMode: Image.PreserveAspectFit
                smooth: true
                mipmap: true
            }
            Text {
                objectName: "titleBarText"
                text: "Yaver Linux"
                color: theme.titleBarText
                font.pixelSize: 12
                font.weight: Font.Medium
                font.letterSpacing: 0.2
            }
            Rectangle {
                objectName: "gameModeTitleBadge"
                visible: !!backend.gameModeActive
                radius: 8
                color: theme.raised
                border.color: theme.warning
                implicitWidth: gmBadgeLbl.implicitWidth + 14
                implicitHeight: 19
                Text {
                    id: gmBadgeLbl
                    anchors.centerIn: parent
                    text: (backend.gameModeStatus && backend.gameModeStatus.status_label_tr)
                        ? String(backend.gameModeStatus.status_label_tr)
                        : "Oyun Modu"
                    textFormat: Text.PlainText
                    color: theme.warning
                    font.pixelSize: 12
                    font.weight: Font.DemiBold
                }
            }
            Item { Layout.fillWidth: true }
        }

        // Anchored directly to customTitleBar's top-right edge so fractional text/DPI
        // layout rounding inside RowLayout can never introduce a 1px right-edge gap.
        Row {
            id: windowControlsRow
            objectName: "windowControlsRow"
            anchors.right: parent.right
            anchors.rightMargin: window.isMaximized ? 0 : 4
            anchors.top: parent.top
            anchors.bottom: parent.bottom
            z: 2
            spacing: window.isMaximized ? 0 : 2

            // Minimize
            Rectangle {
                objectName: "winMinimizeBtn"
                y: Math.round((parent.height - height) / 2)
                width: 34; height: 24; radius: 4
                color: minMouse.containsMouse ? theme.titleBarBtnHover : "transparent"
                Accessible.role: Accessible.Button
                Accessible.name: "Pencereyi küçült"
                Accessible.onPressAction: window.showMinimized()
                Rectangle {
                    anchors.centerIn: parent
                    anchors.verticalCenterOffset: 2
                    width: 9; height: 1.2; radius: 0.6
                    color: minMouse.containsMouse ? theme.titleBarIconHover : theme.titleBarIcon
                }
                MouseArea {
                    id: minMouse
                    anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                    onClicked: window.showMinimized()
                }
            }

            // Maximize / Restore
            Rectangle {
                objectName: "winMaximizeBtn"
                y: Math.round((parent.height - height) / 2)
                width: 34; height: 24; radius: 4
                color: maxMouse.containsMouse ? theme.titleBarBtnHover : "transparent"
                Accessible.role: Accessible.Button
                Accessible.name: window.isMaximized ? "Pencereyi eski boyutuna getir" : "Pencereyi büyüt"
                Accessible.onPressAction: window.isMaximized ? window.showNormal() : window.showMaximized()
                Item {
                    anchors.centerIn: parent
                    width: 9; height: 9
                    Rectangle {
                        visible: !window.isMaximized
                        anchors.fill: parent
                        radius: 1.5
                        color: "transparent"
                        border.width: 1.2
                        border.color: maxMouse.containsMouse ? theme.titleBarIconHover : theme.titleBarIcon
                    }
                    Item {
                        visible: window.isMaximized
                        anchors.fill: parent
                        Rectangle {
                            x: 2; y: 0; width: 7; height: 7; radius: 1
                            color: "transparent"
                            border.width: 1.1
                            border.color: maxMouse.containsMouse ? theme.titleBarIconHover : theme.titleBarIcon
                        }
                        Rectangle {
                            x: 0; y: 2; width: 7; height: 7; radius: 1
                            color: maxMouse.containsMouse ? theme.titleBarBtnHover : theme.titleBarBg
                            border.width: 1.1
                            border.color: maxMouse.containsMouse ? theme.titleBarIconHover : theme.titleBarIcon
                        }
                    }
                }
                MouseArea {
                    id: maxMouse
                    anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                    onClicked: window.isMaximized ? window.showNormal() : window.showMaximized()
                }
            }

            // Close (Fitts's Law: flush to exact top-right pixel when maximized)
            Rectangle {
                objectName: "winCloseBtn"
                y: window.isMaximized ? 0 : Math.round((parent.height - height) / 2)
                width: window.isMaximized ? 40 : 34
                height: window.isMaximized ? parent.height : 24
                radius: window.isMaximized ? 0 : 4
                antialiasing: !window.isMaximized
                color: closeMouse.containsMouse ? "#dc2626" : "transparent"
                Accessible.role: Accessible.Button
                Accessible.name: "Pencereyi kapat"
                Accessible.onPressAction: window.close()
                Item {
                    anchors.centerIn: parent
                    width: 9; height: 9
                    Rectangle {
                        anchors.centerIn: parent
                        width: 11; height: 1.25; radius: 0.6
                        rotation: 45
                        antialiasing: true
                        color: closeMouse.containsMouse ? "#ffffff" : theme.titleBarIcon
                    }
                    Rectangle {
                        anchors.centerIn: parent
                        width: 11; height: 1.25; radius: 0.6
                        rotation: -45
                        antialiasing: true
                        color: closeMouse.containsMouse ? "#ffffff" : theme.titleBarIcon
                    }
                }
                MouseArea {
                    id: closeMouse
                    anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor
                    onClicked: window.close()
                }
            }
        }
    }

    Rectangle {
        id: sidebar; objectName: "navigationPanel"
        visible: backend.navigationOpen && !window.yaverFullscreen
        width: (backend.navigationOpen && !window.yaverFullscreen) ? (window.width < 950 ? 180 : Math.max(210,Math.min(244, window.width * .17))) : 0
        clip: true
        anchors.top: customTitleBar.bottom; anchors.bottom: parent.bottom; anchors.left: parent.left
        color: theme.sidebar
        Rectangle { width: 1; anchors.right: parent.right; height: parent.height; color: theme.borderSubtle }
        ColumnLayout {
            anchors.fill: parent; anchors.margins: window.height < 850 ? 14 : 20; spacing: window.height < 850 ? 8 : 12
            RowLayout {
                Layout.topMargin: 12; spacing: 12
                Rectangle {
                    width: window.height < 850 ? 44 : 52; height: width; radius: 12; color: "transparent"; border.width: 0; clip: true
                    Image {
                        id: sidebarLogo
                        objectName: "sidebarLogo"
                        anchors.fill: parent
                        source: Qt.resolvedUrl("../assets/yaver-linux.png")
                        sourceSize.width: 104
                        sourceSize.height: 104
                        fillMode: Image.PreserveAspectFit
                        smooth: true
                        mipmap: true
                    }
                    Text {
                        objectName: "sidebarLogoFallback"
                        visible: sidebarLogo.status !== Image.Ready
                        anchors.centerIn: parent; text: "Y"; color: theme.accent; font.pixelSize: 22; font.weight: Font.DemiBold
                    }
                }
                Column {
                    spacing: 2
                    Text { text: "YAVER"; color: theme.text; font.pixelSize: 22; font.letterSpacing: 3; font.weight: Font.DemiBold }
                    Text { text: "L I N U X"; color: theme.accentSoft; font.pixelSize: 12; opacity: 0.78 }
                }
            }
            Text { Layout.topMargin: window.height < 850 ? 8 : 20; Layout.leftMargin: 10; text: "ÇALIŞMA ALANI"; color: theme.subtle; font.pixelSize: 12; font.letterSpacing: 1.8 }
            Repeater {
                model: window.navigationItems
                delegate: NavItem {
                    required property var modelData
                    readonly property int targetPage: window.pageIndex(modelData.key)
                    objectName: "nav_" + modelData.key
                    Layout.fillWidth: true
                    implicitHeight: window.height < 850 ? 36 : 40
                    glyph: modelData.glyph
                    text: modelData.title || window.sections[targetPage]
                    selected: modelData.key === "health" ? window.computerPageActive : window.page === targetPage
                    dot: targetPage === window.settingsIndex
                    badgeCount: {
                        var key = modelData.key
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
                    onClicked: window.openPage(modelData.key)
                }
            }
            Item { Layout.fillHeight: true }
            ActivityLine {
                id: activityLine; objectName: "activityLine"
                roomy: window.height >= 850
                Layout.fillWidth: true
                onPressed: window.openPage("overview")
            }
            Rectangle {
                objectName: "sidebarMotto"
                Layout.fillWidth: true; implicitHeight: window.height < 850 ? 78 : 146; radius: 16
                gradient: Gradient { GradientStop { position: 0; color: theme.mottoTop } GradientStop { position: 1; color: theme.mottoBottom } }
                border.color: theme.border
                Column {
                    anchors.centerIn: parent; width: parent.width - 28; spacing: window.height < 850 ? 4 : 14
                    Text { objectName: "mottoTitle"; width: parent.width; text: "ATATÜRK'ÜN İZİNDE."; color: theme.text; font.pixelSize: 15; font.weight: Font.Bold; fontSizeMode: Text.HorizontalFit; minimumPixelSize: 9; maximumLineCount: 1 }
                    Text { objectName: "mottoSubtitle"; width: parent.width; text: "Akıl ve bilim yolunda."; color: theme.textSecondary; font.pixelSize: 12; fontSizeMode: Text.HorizontalFit; minimumPixelSize: 9; maximumLineCount: 1 }
                    Rectangle { width: parent.width; height: 1; color: theme.accentBorder }
                    Text { objectName: "mottoTagline"; width: parent.width; text: "YAVER LINUX • TÜRKÇE ASİSTAN"; color: theme.accent; font.pixelSize: 12; fontSizeMode: Text.HorizontalFit; minimumPixelSize: 6; maximumLineCount: 1 }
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
                        font.pixelSize: 12
                    }
                    Text { text: "v" + (backend.about ? backend.about.appVersion : "0.1.0") + "  /  KDE & Wayland"; color: theme.subtle; font.pixelSize: 12 }
                }
            }
        }
    }

    ColumnLayout {
        id: workspace
        anchors.left: sidebar.right; anchors.right: parent.right; anchors.top: customTitleBar.bottom; anchors.bottom: parent.bottom
        anchors.leftMargin: window.yaverFullscreen ? 0 : (window.width < 950 ? 16 : 26)
        anchors.rightMargin: window.yaverFullscreen ? 0 : (window.width < 950 ? 16 : 26)
        anchors.topMargin: window.yaverFullscreen ? 0 : 18
        anchors.bottomMargin: window.yaverFullscreen ? 0 : 14
        spacing: window.yaverFullscreen ? 0 : (window.height < 850 ? 10 : 16)
        // Doğrulanmış uygulama güncelleme şeridi (sistem ve bileşen güncellemelerinden bağımsız)
        Rectangle {
            id: appUpdateBanner
            objectName: "appUpdateBanner"
            visible: !window.yaverFullscreen && !!backend.appUpdates && backend.appUpdates.bannerVisible
            Layout.fillWidth: true
            implicitHeight: appUpdateBannerCol.implicitHeight + 18
            radius: 10
            color: (backend.appUpdates && backend.appUpdates.mandatoryActive) ? theme.dangerBg : theme.surfaceAlt
            border.color: (backend.appUpdates && backend.appUpdates.mandatoryActive) ? theme.danger : theme.accent
            ColumnLayout {
                id: appUpdateBannerCol
                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 10
                spacing: 6
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            objectName: "appUpdateBannerTitle"
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            textFormat: Text.PlainText
                            color: theme.text
                            font.pixelSize: 13
                            font.weight: Font.DemiBold
                            text: backend.appUpdates && backend.appUpdates.restartRequired
                                ? ("Yaver Linux güncellendi — değişiklikler için uygulamayı yeniden başlatın (bilgisayar yeniden başlatılmaz)")
                                : ("Yeni Yaver Linux sürümü hazır: v" + (backend.appUpdates ? backend.appUpdates.currentVersion : "")
                                    + " → v" + (backend.appUpdates ? backend.appUpdates.availableVersion : "")
                                    + " · " + (backend.appUpdates ? backend.appUpdates.updateLevelLabel : ""))
                        }
                        Text {
                            objectName: "appUpdateBannerSubtitle"
                            Layout.fillWidth: true
                            wrapMode: Text.WordWrap
                            textFormat: Text.PlainText
                            color: theme.textSecondary
                            font.pixelSize: 12
                            text: backend.appUpdates && backend.appUpdates.installing
                                ? backend.appUpdates.stageMessage
                                : (backend.appUpdates && backend.appUpdates.errorMessage.length > 0
                                    ? backend.appUpdates.errorMessage
                                    : (backend.appUpdates && backend.appUpdates.releaseNotes.length > 0
                                        ? backend.appUpdates.releaseNotes.split("\n")[0]
                                        : "İmzası doğrulanmış kararlı sürüm · Hesaplar, hafıza ve ayarlar korunur."))
                        }
                    }
                    ActionButton {
                        objectName: "bannerUpdateDetailsBtn"
                        text: "Yenilikler"
                        quiet: true
                        visible: backend.appUpdates && !backend.appUpdates.restartRequired
                        onClicked: appUpdateDialog.open()
                    }
                    ActionButton {
                        objectName: "bannerUpdateNowBtn"
                        text: backend.appUpdates && backend.appUpdates.installing ? "Güncelleniyor…" : "Şimdi Güncelle"
                        primary: true
                        visible: backend.appUpdates && !backend.appUpdates.restartRequired
                        enabled: backend.appUpdates && !backend.appUpdates.installing && !backend.busy
                        onClicked: backend.appUpdates.startUpdate()
                    }
                    ActionButton {
                        objectName: "bannerUpdateLaterBtn"
                        text: "Daha Sonra"
                        quiet: true
                        visible: backend.appUpdates && !backend.appUpdates.mandatoryActive && !backend.appUpdates.installing && !backend.appUpdates.restartRequired
                        onClicked: backend.appUpdates.dismissForNow()
                    }
                    ActionButton {
                        objectName: "bannerRestartAppBtn"
                        text: "Yaver'i Yeniden Başlat"
                        primary: true
                        visible: backend.appUpdates && backend.appUpdates.restartRequired
                        onClicked: backend.appUpdates.restartNow()
                    }
                }
                UiProgress {
                    objectName: "bannerUpdateProgress"
                    visible: backend.appUpdates && backend.appUpdates.installing
                    Layout.fillWidth: true
                    from: 0; to: 1
                    value: backend.appUpdates ? backend.appUpdates.progress : 0
                }
            }
        }

        Loader {
            Layout.fillWidth: true
            active: window.pageKeys[window.page] !== "overview" && window.pageKeys[window.page] !== "yaver"
            visible: active
            sourceComponent: ConversationHeader {
                overview: false; pageTitle: window.sections[window.page]
                rootDialog: rootModeDialog
            }
        }

        // Three pages of one subject: one track with the current page raised, so it is not read as three buttons.
        Rectangle {
            visible: window.computerPageActive
            implicitWidth: computerSegments.implicitWidth + 6
            implicitHeight: computerSegments.implicitHeight + 6
            radius: theme.radiusControl + 3; color: theme.controlSoft
            Row {
            id: computerSegments
            anchors.centerIn: parent
            spacing: 2
            Repeater {
                model: window.computerPages
                delegate: ActionButton {
                    required property string modelData
                    objectName: modelData === "health" ? "nav_computer_health" : "nav_" + modelData
                    text: window.sections[window.pageIndex(modelData)]
                    selected: window.pageKeys[window.page] === modelData
                    segment: true
                    compact: true
                    onClicked: window.openPage(modelData)
                }
            }
            }
        }

        StackLayout {
            Layout.fillWidth: true; Layout.fillHeight: true; currentIndex: window.page
            OverviewPage { rootDialog: rootModeDialog; animate: !backend.reducedMotion && !backend.orbPaused && window.visibility !== Window.Minimized && window.visible && window.active }
            Loader {
                id: yaverPageLoader
                active: window._isPageActive(1) || (backend.voice && (backend.voice.active || backend.voice.continuous))
                source: active ? "YaverPage.qml" : ""
                onLoaded: {
                    if (!item) return
                    item.animate = Qt.binding(function() { return !backend.reducedMotion && !backend.orbPaused && window.visibility !== Window.Minimized && window.visible && window.active })
                    item.fullscreenActive = Qt.binding(function() { return window.yaverFullscreen })
                    item.toggleFullscreenRequested.connect(window.toggleYaverFullscreen)
                    item.openVoiceSettingsRequested.connect(function() {
                        window._pendingSettingsCategory = 2
                        window.openPage("settings")
                        if (settingsPageLoader.item) {
                            window._pendingSettingsCategory = -1
                            settingsPageLoader.item.currentCategory = 2
                        }
                    })
                }
            }
            Loader {
                id: healthPageLoader
                active: window._isPageActive(2)
                source: active ? "HealthSecurityPage.qml" : ""
                onLoaded: {
                    if (!item) return
                    item.scope = "health"
                    if (window._pendingHealthIssue.length > 0 && typeof item.openIssue === "function") {
                        var det = window._pendingHealthIssue
                        window._pendingHealthIssue = ""
                        item.openIssue(det)
                    }
                }
            }
            Loader {
                id: securityPageLoader
                active: window._isPageActive(3)
                source: active ? "HealthSecurityPage.qml" : ""
                onLoaded: {
                    if (!item) return
                    item.scope = "security"
                    if (window._pendingSecurityIssue.length > 0 && typeof item.openIssue === "function") {
                        var det = window._pendingSecurityIssue
                        window._pendingSecurityIssue = ""
                        item.openIssue(det)
                    }
                }
            }
            Loader {
                id: automationPageLoader
                active: window._isPageActive(4)
                source: active ? "AutomationPage.qml" : ""
            }
            Loader {
                id: learningPageLoader
                active: window._isPageActive(5)
                source: active ? "LearningCenterPage.qml" : ""
            }
            Loader {
                id: softwarePageLoader
                active: window._isPageActive(6)
                source: active ? "SoftwarePage.qml" : ""
            }
            Loader {
                id: hardwarePageLoader
                active: window._isPageActive(7)
                source: active ? "HardwarePage.qml" : ""
            }
            Loader {
                id: logsPageLoader
                active: window._isPageActive(8)
                source: active ? "LogsPage.qml" : ""
            }
            Loader {
                id: settingsPageLoader
                active: window._isPageActive(9)
                source: active ? "SettingsPage.qml" : ""
                onLoaded: {
                    if (window._pendingSettingsCategory >= 0 && item) {
                        var cat = window._pendingSettingsCategory
                        window._pendingSettingsCategory = -1
                        item.currentCategory = cat
                    }
                }
            }
            Loader {
                id: knowledgePageLoader
                active: window._isPageActive(window.pageIndex("knowledge"))
                sourceComponent: UiScrollView {
                    id: knowledgeScroll
                    clip: true
                    contentWidth: availableWidth
                    KnowledgeHubPanel { width: knowledgeScroll.availableWidth }
                }
            }
        }
        Text {
            Layout.fillWidth: true
            horizontalAlignment: Text.AlignRight
            visible: text.length > 0
            text: backend.packages.busy ? backend.packages.state
                : (backend.network.busy && window.page !== 0) ? "Web verisi alınıyor…" : ""  // a running task: ActivityLine
            color: theme.subtle; font.pixelSize: 12
        }
    }

    Connections {
        target: backend
        function onVoiceSetupRequested() {
            window._pendingSettingsCategory = 2
            window.page = window.settingsIndex
            if (settingsPageLoader.item) {
                window._pendingSettingsCategory = -1
                settingsPageLoader.item.currentCategory = 2
            }
        }
        function onConversationOpened() { window.page=0 }
        function onShowcasePageRequested(idx) {
            if (idx >= 0 && idx < window.settingsIndex) {
                window.page = idx
            }
        }
        function onNotificationNavigateRequested(pageKey, detailId) {
            window.openPage(pageKey)
            if (detailId && pageKey === "security") {
                if (securityPageLoader.item && typeof securityPageLoader.item.openIssue === "function") {
                    securityPageLoader.item.openIssue(detailId)
                } else {
                    window._pendingSecurityIssue = String(detailId)
                }
            } else if (detailId && pageKey === "health") {
                if (healthPageLoader.item && typeof healthPageLoader.item.openIssue === "function") {
                    healthPageLoader.item.openIssue(detailId)
                } else {
                    window._pendingHealthIssue = String(detailId)
                }
            }
            if (pageKey === "settings" && detailId === "updates") {
                if (settingsPageLoader.item) {
                    settingsPageLoader.item.currentCategory = 6
                } else {
                    window._pendingSettingsCategory = 6
                }
            } else if (pageKey === "settings" && detailId === "privacy") {
                if (settingsPageLoader.item)
                    settingsPageLoader.item.currentCategory = 5
                else
                    window._pendingSettingsCategory = 5
            } else if (pageKey === "settings" && detailId === "app-update") {
                if (settingsPageLoader.item) {
                    settingsPageLoader.item.currentCategory = 7
                } else {
                    window._pendingSettingsCategory = 7
                }
                if (backend.appUpdates && backend.appUpdates.updateAvailable) {
                    appUpdateDialog.open()
                }
            }
        }
    }
    Connections {
        target: backend.voice
        function onApiConsentRequested() { transcriptionConsent.open() }
        function onChanged() { if (backend.voice.state !== "stt_permission" && transcriptionConsent.visible) transcriptionConsent.close() }
    }
    UiDialog {
        id: appUpdateDialog
        objectName: "appUpdateDialog"
        modal: true
        anchors.centerIn: parent
        preferredWidth: 560
        title: "Yaver Linux Güncellemesi · v" + (backend.appUpdates ? backend.appUpdates.availableVersion : "")
        footer: UiDialogActions {
            ActionButton {
                objectName: "dialogUpdateLaterBtn"
                text: "Daha Sonra"
                quiet: true
                visible: backend.appUpdates && !backend.appUpdates.mandatoryActive && !backend.appUpdates.installing
                onClicked: { backend.appUpdates.dismissForNow(); appUpdateDialog.close() }
            }
            ActionButton {
                objectName: "dialogUpdateNowBtn"
                text: backend.appUpdates && backend.appUpdates.installing ? "Güncelleniyor…" : "Şimdi Güncelle"
                primary: true
                enabled: backend.appUpdates && !backend.appUpdates.installing && !backend.busy
                onClicked: backend.appUpdates.startUpdate()
            }
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 8
            Text {
                Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                text: "Mevcut sürüm: v" + (backend.appUpdates ? backend.appUpdates.currentVersion : "")
                    + " → Yeni sürüm: v" + (backend.appUpdates ? backend.appUpdates.availableVersion : "")
                    + " (" + (backend.appUpdates ? backend.appUpdates.updateLevelLabel : "") + ")"
            }
            Text {
                Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                color: theme.textSecondary; font.pixelSize: 12
                text: backend.appUpdates ? backend.appUpdates.releaseNotes : ""
            }
            UiProgress {
                visible: backend.appUpdates && backend.appUpdates.installing
                Layout.fillWidth: true; from: 0; to: 1
                value: backend.appUpdates ? backend.appUpdates.progress : 0
            }
            Text {
                Layout.fillWidth: true; wrapMode: Text.WordWrap; font.pixelSize: 12; color: theme.subtle
                text: "Ed25519 imza ve SHA-256 doğrulaması yapılır. Hesaplar, hafıza, öğrenme kayıtları ve ayarlar korunur; başarısız olursa otomatik geri dönülür."
            }
        }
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
    // Built when it is needed and given back when it closes: most starts never show it.
    Loader {
        id: setupWizardLoader
        readonly property bool needed: typeof setupWizard !== "undefined" && setupWizard.needed
        active: false
        function show() { active = true; if (!item.opened) item.open() }
        sourceComponent: SetupWizard {
            parent: Overlay.overlay
            onClosed: Qt.callLater(function() { if (!visible) setupWizardLoader.active = false })
        }
        Component.onCompleted: if (needed && !window.backgroundLaunch) Qt.callLater(show)
        Connections {
            target: typeof setupWizard !== "undefined" ? setupWizard : null
            function onChanged() { if (setupWizardLoader.needed) setupWizardLoader.show() }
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

    // Native Wayland 8-edge resize handles when windowed (no blue outer border)
    Item {
        id: waylandResizeHandles
        objectName: "waylandResizeHandles"
        visible: !window.yaverFullscreen && !window.isMaximized && window.visibility === Window.Windowed
        anchors.fill: parent
        z: 100
        readonly property int edgeSize: 5
        readonly property int cornerSize: 8

        MouseArea { anchors.left: parent.left; anchors.top: parent.top; anchors.bottom: parent.bottom; anchors.topMargin: parent.cornerSize; anchors.bottomMargin: parent.cornerSize; width: parent.edgeSize; cursorShape: Qt.SizeHorCursor; onPressed: if (window.startSystemResize) window.startSystemResize(Qt.LeftEdge) }
        MouseArea { anchors.right: parent.right; anchors.top: parent.top; anchors.bottom: parent.bottom; anchors.topMargin: parent.cornerSize; anchors.bottomMargin: parent.cornerSize; width: parent.edgeSize; cursorShape: Qt.SizeHorCursor; onPressed: if (window.startSystemResize) window.startSystemResize(Qt.RightEdge) }
        MouseArea { anchors.top: parent.top; anchors.left: parent.left; anchors.right: parent.right; anchors.leftMargin: parent.cornerSize; anchors.rightMargin: parent.cornerSize; height: parent.edgeSize; cursorShape: Qt.SizeVerCursor; onPressed: if (window.startSystemResize) window.startSystemResize(Qt.TopEdge) }
        MouseArea { anchors.bottom: parent.bottom; anchors.left: parent.left; anchors.right: parent.right; anchors.leftMargin: parent.cornerSize; anchors.rightMargin: parent.cornerSize; height: parent.edgeSize; cursorShape: Qt.SizeVerCursor; onPressed: if (window.startSystemResize) window.startSystemResize(Qt.BottomEdge) }
        MouseArea { anchors.left: parent.left; anchors.top: parent.top; width: parent.cornerSize; height: parent.cornerSize; cursorShape: Qt.SizeFDiagCursor; onPressed: if (window.startSystemResize) window.startSystemResize(Qt.LeftEdge | Qt.TopEdge) }
        MouseArea { anchors.right: parent.right; anchors.top: parent.top; width: parent.cornerSize; height: parent.cornerSize; cursorShape: Qt.SizeBDiagCursor; onPressed: if (window.startSystemResize) window.startSystemResize(Qt.RightEdge | Qt.TopEdge) }
        MouseArea { anchors.left: parent.left; anchors.bottom: parent.bottom; width: parent.cornerSize; height: parent.cornerSize; cursorShape: Qt.SizeBDiagCursor; onPressed: if (window.startSystemResize) window.startSystemResize(Qt.LeftEdge | Qt.BottomEdge) }
        MouseArea { anchors.right: parent.right; anchors.bottom: parent.bottom; width: parent.cornerSize; height: parent.cornerSize; cursorShape: Qt.SizeFDiagCursor; onPressed: if (window.startSystemResize) window.startSystemResize(Qt.RightEdge | Qt.BottomEdge) }
    }
}

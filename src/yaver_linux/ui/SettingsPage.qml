import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

Rectangle {
    id: settings
    objectName: "settingsPage"
    property alias currentCategory: category.currentIndex
    Theme { id: theme }

    readonly property var lrn: (typeof learning !== "undefined" && learning) ? learning : null
    // Read only for its own category: it measures what the computer is doing right now.
    readonly property var learningPrefs: (category.currentIndex === 7 && lrn && typeof lrn.learningResourcePrefs !== "undefined" && lrn.learningResourcePrefs) ? lrn.learningResourcePrefs : ({})
    readonly property bool sideNavigation: width >= 820
    readonly property var activeMeta: category.categories[Math.max(0, Math.min(category.currentIndex, category.categories.length - 1))]

    readonly property var searchTerms: normalizeSearch(settingsSearch.text).split(/\s+/).filter(function(term) { return term.length > 0 })
    readonly property var matchingCategories: category.categories.filter(function(entry) {
        var words = settings.normalizeSearch(entry.title + " " + entry.subtitle + " " + entry.keywords)
        return settings.searchTerms.every(function(term) { return words.indexOf(term) !== -1 })
    })

    radius: theme.radiusCard
    color: theme.background
    border.color: theme.border
    clip: true

    function _callLrn(methodName, arg1, arg2) {
        if (!lrn) return false
        var fn = lrn[methodName]
        if (typeof fn !== "function") return false
        if (arguments.length === 1) fn()
        else if (arguments.length === 2) fn(arg1)
        else fn(arg1, arg2)
        return true
    }

    function _setLearningAutoEnabled(val) {
        if (!settings._callLrn("setLearningAutoEnabled", Boolean(val))) {
            if (lrn) lrn.setSettingBool("enabled", Boolean(val))
        }
    }

    function _pauseLearningManually(reason) {
        settings._callLrn("pauseLearningManually", String(reason || "Kullanıcı tarafından geçici duraklatıldı"))
    }

    function _resumeLearningManually() {
        if (!settings._callLrn("resumeLearningManually")) {
            if (lrn) lrn.setSettingBool("enabled", true)
        }
    }

    function _updateLearningPerfSetting(key, val) {
        settings._callLrn("updateLearningPerfSetting", String(key), val)
    }

    function _runLearningMaintenanceNow() {
        if (!lrn) return
        var fn = lrn["runMaintenanceNow"]
        if (typeof fn === "function") {
            try {
                fn("auto")
            } catch (err) {
                try { fn() } catch (err2) {}
            }
        }
    }

    function _undoLastLearningMaintenance() {
        settings._callLrn("undoLastMaintenance")
    }

    function normalizeSearch(value) {
        return String(value || "").replace(/İ/g, "i").toLowerCase()
            .replace(/[ışğüöç]/g, function(letter) {
                return ({ "ı": "i", "ş": "s", "ğ": "g", "ü": "u", "ö": "o", "ç": "c" })[letter]
            })
    }

    function selectCategory(index) {
        settingsSearch.clear()
        category.currentIndex = index
        settings.resetScroll()
    }

    function openCategoryByKey(key) {
        var norm = String(key || "").trim().toLowerCase()
        if (norm === "learning" || norm === "learning-performance" || norm === "learning_perf")
            norm = "learning_performance"
        for (var i = 0; i < category.categories.length; i++) {
            if (category.categories[i].key === norm) {
                settings.selectCategory(i)
                return true
            }
        }
        return false
    }

    function _applyPendingWindowCategory() {
        var win = settings.Window.window
        if (win && typeof win._pendingSettingsCategory === "number" && win._pendingSettingsCategory >= 0) {
            var targetIdx = win._pendingSettingsCategory
            win._pendingSettingsCategory = -1
            if (targetIdx < category.categories.length)
                category.currentIndex = targetIdx
        }
    }

    onVisibleChanged: {
        if (visible) settings._applyPendingWindowCategory()
    }

    function expandGeneralSection(section) {
        if (section === "privacy") {
            category.currentIndex = 5
            return
        }
        category.currentIndex = 0
        personalCard.expanded = (section === "personal")
        memoryCard.expanded = (section === "memory")
        backgroundCard.expanded = (section === "background")
    }

    function resetScroll() {
        if (contentScroll.ScrollBar.vertical)
            contentScroll.ScrollBar.vertical.position = 0
        if (contentScroll.contentItem && contentScroll.contentItem.contentY !== undefined)
            contentScroll.contentItem.contentY = 0
    }

    GridLayout {
        anchors.fill: parent
        columns: settings.sideNavigation ? 2 : 1
        columnSpacing: 0
        rowSpacing: 0

        // Integrated left navigation rail (wide) or top category bar (narrow)
        Rectangle {
            id: category
            objectName: "settingsCategory"
            // KRİTİK: İndeks 0..7 mevcut Main.qml bağlantıları (2=Sesli Asistan, 6=Bileşen Güncellemeleri) için sabit korunur.
            readonly property var categories: SettingsCategories.list
            property int currentIndex: 0
            readonly property int count: categories.length
            onCurrentIndexChanged: {
                settings.resetScroll()
                if (currentIndex === 6 && backend.componentUpdates)
                    backend.componentUpdates.populate()
                if (currentIndex === 7 && settings.lrn)
                    settings.lrn.refresh()
            }

            color: theme.sidebar
            Layout.fillHeight: settings.sideNavigation
            Layout.fillWidth: !settings.sideNavigation
            Layout.preferredWidth: settings.sideNavigation ? (settings.width >= 1140 ? 276 : 248) : settings.width
            implicitHeight: settings.sideNavigation ? 0 : (navColumn.implicitHeight + 20)

            ColumnLayout {
                id: navColumn
                anchors.fill: parent
                anchors.leftMargin: settings.sideNavigation ? 14 : 12
                anchors.rightMargin: settings.sideNavigation ? 14 : 12
                anchors.topMargin: settings.sideNavigation ? 18 : 10
                anchors.bottomMargin: settings.sideNavigation ? 16 : 10
                spacing: settings.sideNavigation ? 10 : 8

                UiSearchField {
                    id: settingsSearch
                    objectName: "settingsSearchField"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 0
                    Accessible.name: "Ayarlarda ara"
                    placeholderText: "Ayarlarda ara…"
                    onAccepted: {
                        if (settings.searchTerms.length && settings.matchingCategories.length)
                            settings.openCategoryByKey(settings.matchingCategories[0].key)
                    }
                    Keys.onEscapePressed: clear()
                }

                UiCombo {
                    objectName: "settingsCompactCategory"
                    visible: !settings.sideNavigation && settings.searchTerms.length === 0
                    Layout.fillWidth: true
                    label: "Ayar kategorisi"
                    model: category.categories.map(function(entry) { return entry.title })
                    currentIndex: category.currentIndex
                    onActivated: settings.selectCategory(currentIndex)
                }

                GridLayout {
                    id: categoryGrid
                    Layout.fillWidth: true
                    visible: settings.sideNavigation || settings.searchTerms.length > 0
                    columns: settings.sideNavigation ? 1 : (settings.width >= 560 ? 3 : 2)
                    columnSpacing: 6
                    rowSpacing: settings.sideNavigation ? 8 : 6
                    Repeater {
                        model: category.categories
                        delegate: NavItem {
                            required property int index
                            required property var modelData
                            objectName: "settingsCategory" + index
                            visible: settings.matchingCategories.some(function(entry) { return entry.key === modelData.key })
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            Layout.preferredWidth: 1
                            implicitHeight: settings.sideNavigation ? 48 : 44
                            iconSize: settings.sideNavigation ? 20 : 18
                            textSize: settings.sideNavigation ? 14 : 13
                            leftPadding: settings.sideNavigation ? 16 : 12
                            rightPadding: settings.sideNavigation ? 14 : 10
                            text: modelData.title
                            glyph: modelData.glyph
                            selected: category.currentIndex === index
                            onClicked: settings.selectCategory(index)
                        }
                    }
                }

                Text {
                    Layout.fillWidth: true
                    visible: settings.matchingCategories.length === 0
                    text: "Eşleşen ayar kategorisi bulunamadı."
                    textFormat: Text.PlainText
                    color: theme.textSecondary
                    font.pixelSize: theme.fontBody
                    wrapMode: Text.WordWrap
                }

                Item { visible: settings.sideNavigation; Layout.fillHeight: true }
            }

            // Seamless divider between navigation and right content pane
            Rectangle {
                visible: settings.sideNavigation
                width: 1
                anchors.top: parent.top
                anchors.bottom: parent.bottom
                anchors.right: parent.right
                color: theme.borderSubtle
            }
            Rectangle {
                visible: !settings.sideNavigation
                height: 1
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.bottom: parent.bottom
                color: theme.borderSubtle
            }
        }

        // Integrated right content pane with sticky category header + smooth scroll area
        ColumnLayout {
            Layout.fillWidth: true
            Layout.fillHeight: true
            spacing: 0

            Rectangle {
                id: categoryHeader
                objectName: "settingsCategoryHeader"
                Layout.fillWidth: true
                implicitHeight: headerRow.implicitHeight + 24
                color: theme.surface
                RowLayout {
                    id: headerRow
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.verticalCenter: parent.verticalCenter
                    anchors.leftMargin: 20
                    anchors.rightMargin: 20
                    spacing: 12
                    Rectangle {
                        width: 36; height: 36; radius: 10
                        color: Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.14)
                        border.color: Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.34)
                        LineIcon {
                            anchors.centerIn: parent
                            kind: settings.activeMeta.glyph
                            width: 18; height: 18
                            ink: theme.accent
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            objectName: "settingsActiveTitle"
                            Layout.fillWidth: true
                            text: settings.activeMeta.title
                            textFormat: Text.PlainText
                            color: theme.text
                            font.pixelSize: 18
                            font.weight: Font.DemiBold
                        }
                        Text {
                            Layout.fillWidth: true
                            text: settings.activeMeta.subtitle
                            textFormat: Text.PlainText
                            color: theme.muted
                            font.pixelSize: 12
                            wrapMode: Text.WordWrap
                        }
                    }
                }
                Rectangle {
                    height: 1
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.bottom: parent.bottom
                    color: theme.borderSubtle
                }
            }

            UiScrollView {
                id: contentScroll
                objectName: "settingsContentScroll"
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                contentWidth: availableWidth
                leftPadding: 20
                rightPadding: 20
                topPadding: 14
                bottomPadding: 18

                ColumnLayout {
                    width: contentScroll.availableWidth
                    spacing: 12

                    // 0. Genel (4 düzenli açılıp kapanabilen kart)
                    ColumnLayout {
                        objectName: "generalSettings"
                        visible: category.currentIndex === 0
                        Layout.fillWidth: true
                        spacing: 8

                        CollapsibleCard {
                            Layout.fillWidth: true
                            title: "Başlangıç ve sistem tepsisi"
                            glyph: "settings"
                            expanded: true

                            UiSwitch { objectName: "startAtLogin"; text: "Oturum açıldığında Yaver'i başlat"; checked: backend.startAtLogin; onToggled: backend.setStartAtLogin(checked) }
                            UiSwitch { objectName: "startInBackground"; text: "Otomatik başlangıçta arka planda aç"; checked: backend.startInBackground; onToggled: backend.setStartInBackground(checked) }
                            UiSwitch { objectName: "closeToTray"; text: "Pencereyi kapatınca sistem tepsisine al"; checked: backend.closeToTray; onToggled: backend.setCloseToTray(checked) }
                            UiSwitch { objectName: "startupVoiceGreeting"; text: "Yaver penceresi gün içinde ilk kez açıldığında sesli karşıla"; checked: backend.startupVoiceGreeting; onToggled: backend.setStartupVoiceGreeting(checked) }
                            Text {
                                objectName: "startupVoiceGreetingStatus"
                                Layout.fillWidth: true
                                text: backend.voice.enabled || !backend.startupVoiceGreeting
                                    ? backend.startupVoiceGreetingStatus
                                    : "Etkin ancak Sesli Asistan kapalı olduğu için sesli karşılama çalışmayacak."
                                color: theme.muted
                                font.pixelSize: 12
                                wrapMode: Text.WordWrap
                            }
                            Text { Layout.fillWidth: true; visible: text.length > 0; text: backend.desktopStartupError; color: theme.warning; wrapMode: Text.WordWrap }
                            ActionButton { objectName: "reopenSetupWizard"; compact: true; text: "Kurulum sihirbazını aç"; visible: typeof setupWizard !== "undefined"; onClicked: setupWizard.reopen() }
                        }

                        CollapsibleCard {
                            id: statusOrbCard
                            objectName: "generalStatusOrbCard"
                            Layout.fillWidth: true
                            title: "Masaüstü durum küresi"
                            subtitle: typeof statusOrb !== "undefined" && statusOrb && statusOrb.enabled ? "Etkin" : "Kapalı"
                            glyph: "orb"
                            visible: typeof statusOrb !== "undefined" && statusOrb !== null
                            expanded: false

                            Loader {
                                Layout.fillWidth: true
                                active: typeof statusOrb !== "undefined" && statusOrb !== null
                                sourceComponent: Component {
                                    StatusOrbSettings {
                                        orb: statusOrb
                                    }
                                }
                            }
                        }

                        CollapsibleCard {
                            id: personalCard
                            objectName: "generalPersonalCard"
                            toggleObjectName: "toggleGeneralPersonal"
                            Layout.fillWidth: true
                            title: "Kişisel tercihler"
                            subtitle: "Hitap, kayıtlı konum ve yanıt dili"
                            glyph: "user"
                            expanded: true

                            Text { text: "İsim ve hitap"; color: theme.textSecondary; font.pixelSize: 12 }
                            RowLayout {
                                Layout.fillWidth: true; spacing: 8
                                SettingInput { id: address; objectName: "addressName"; text: backend.addressName; placeholderText: "İsim (isteğe bağlı)"; maximumLength: 60; Layout.fillWidth: true }
                                ActionButton { objectName: "saveAddressName"; text: "Kaydet"; enabled: address.text.trim() !== backend.addressName; onClicked: backend.setAddressName(address.text) }
                            }
                            Text { text: "Kayıtlı konum"; color: theme.textSecondary; font.pixelSize: 12 }
                            RowLayout {
                                Layout.fillWidth: true; spacing: 8
                                SettingInput { id: savedPlace; objectName: "savedLocation"; text: backend.network.savedLocation; placeholderText: "Şehir ve ilçe"; maximumLength: 120; Layout.fillWidth: true }
                                ActionButton { objectName: "saveLocation"
                                    // The same name again starts the search anew: the way back from a wrongly chosen place.
                                    readonly property bool again: savedPlace.text.trim() === backend.network.savedLocation
                                    text: again && backend.network.savedPlaceChosen ? "Yeniden seç" : "Kaydet"
                                    enabled: !again || backend.network.savedPlaceChosen
                                    onClicked: backend.network.saveLocation(savedPlace.text) }
                                ActionButton { objectName: "clearLocation"; text: "Sil"; quiet: true; enabled: backend.network.savedLocation.length > 0; onClicked: backend.network.clearLocation() }
                            }
                            Text { visible: text.length > 0; Layout.fillWidth: true; text: backend.network.status; color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap }
                            Text { text: "Varsayılan yanıt dili"; color: theme.textSecondary; font.pixelSize: 12 }
                            UiCombo { label: "Varsayılan yanıt dili"; objectName: "defaultLanguage"; Layout.fillWidth: true; model: ["Türkçe", "İngilizce"]; currentIndex: backend.defaultLanguage === "en" ? 1 : 0; onActivated: backend.setDefaultLanguage(currentIndex === 1 ? "en" : "tr") }
                        }

                        CollapsibleCard {
                            id: proactiveBriefingCard
                            objectName: "generalProactiveBriefingCard"
                            toggleObjectName: "toggleGeneralProactiveBriefing"
                            Layout.fillWidth: true
                            title: "Proaktif Asistan ve Kişisel Sabah Brifingi"
                            subtitle: (backend.proactivePrefs && backend.proactivePrefs.enabled ? "Proaktif etkin" : "Proaktif kapalı") + " · Brifing saati " + ((backend.briefingPrefs && backend.briefingPrefs.scheduled_time) ? backend.briefingPrefs.scheduled_time : "08:30")
                            glyph: "bell"
                            expanded: false

                            Loader {
                                active: proactiveBriefingCard.expanded
                                visible: active
                                Layout.fillWidth: true
                                sourceComponent: ProactiveBriefingPanel {
                                    embedded: true
                                }
                            }
                        }

                        CollapsibleCard {
                            objectName: "generalKnowledgeHubCard"
                            toggleObjectName: "toggleGeneralKnowledgeHub"
                            Layout.fillWidth: true
                            title: "Bilgi Merkezi"
                            subtitle: "Yerel belge klasörleri ve arama"
                            glyph: "search"
                            expanded: false

                            ActionButton {
                                objectName: "openKnowledgeHubPage"
                                text: "Bilgi Merkezi’ni aç"
                                onClicked: {
                                    var window = settings.Window.window
                                    if (window && typeof window.openPage === "function")
                                        window.openPage("knowledge")
                                }
                            }
                        }

                        CollapsibleCard {
                            id: memoryCard
                            objectName: "generalMemoryCard"
                            toggleObjectName: "toggleGeneralMemory"
                            Layout.fillWidth: true
                            title: "Hafıza ve konuşma geçmişi"
                            subtitle: "Kalıcı hafıza notları, son " + backend.memory.maxConversations + " konuşma" + (backend.memory.archivedHistoryCount > 0 ? " ve " + backend.memory.archivedHistoryCount + " arşivlenmiş konuşma" : "")
                            glyph: "clock"
                            expanded: false

                            MemorySettings {
                                embedded: true
                                Layout.fillWidth: true
                            }
                        }

                        CollapsibleCard {
                            id: backgroundCard
                            objectName: "generalBackgroundCard"
                            toggleObjectName: "toggleGeneralBackground"
                            Layout.fillWidth: true
                            title: "Arka plan araştırması"
                            subtitle: backend.backgroundResearch.enabled ? "Etkin · " + backend.backgroundResearch.interval + " dk sıklık" : "Kapalı"
                            glyph: "search"
                            expanded: false

                            BackgroundResearchSettings {
                                embedded: true
                                Layout.fillWidth: true
                            }
                        }
                    }

                    // 1. Hesaplar ve Abonelikler
                    SettingsSection {
                        shown: category.currentIndex === 1
                        sourceComponent: AccountSettings { }
                    }

                    // 2. Sesli Asistan
                    SettingsSection {
                        shown: category.currentIndex === 2
                        sourceComponent: VoiceSettings { }
                    }

                    // 3. Görünüm
                    SettingsSection {
                        shown: category.currentIndex === 3
                        sourceComponent: AppearanceSettings { }
                    }

                    // 4. İnternet
                    SettingsSection {
                        shown: category.currentIndex === 4
                        sourceComponent: NetworkSettings { }
                    }

                    // 5. Gizlilik ve Güvenlik
                    SettingsSection {
                        shown: category.currentIndex === 5
                        sourceComponent: PrivacySettings { }
                    }

                    // 6. Bileşen Güncellemeleri
                    SettingsSection {
                        shown: category.currentIndex === 6 && !!backend.componentUpdates
                        sourceComponent: ComponentUpdates { service: backend.componentUpdates }
                    }

                    // 8. Hakkında (en sonda)
                    SettingsSection {
                        shown: category.currentIndex === 8
                        sourceComponent: AboutSettings { }
                    }

                    // 7. Öğrenme ve Performans (bağımsız, tembel yüklenen sekme)
                    Loader {
                        id: learningPerformanceLoader
                        objectName: "learningPerformanceSettingsLoader"
                        active: category.currentIndex === 7
                        visible: active
                        Layout.fillWidth: true
                        sourceComponent: LearningPerformanceSettings { }
                    }
                }
            }
        }
    }
}

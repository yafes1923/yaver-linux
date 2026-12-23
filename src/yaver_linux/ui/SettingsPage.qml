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
    readonly property var learningPrefs: (category.currentIndex === 8 && lrn && typeof lrn.learningResourcePrefs !== "undefined" && lrn.learningResourcePrefs) ? lrn.learningResourcePrefs : ({})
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
            readonly property var categories: [
                {key: "general", title: "Genel", subtitle: "Kişisel tercihler, hafıza ve arka plan araştırması", keywords: "oturum başlangıç sistem tepsisi bildirim konum dil proaktif öneri sabah brifingi sessiz saatler bilgi merkezi belge indeks arka plan araştırma", glyph: "settings"},
                {key: "accounts", title: "Hesaplar ve Abonelikler", subtitle: "ChatGPT aboneliği, OpenAI API bağlantısı ve model seçimi", keywords: "hesap giriş çıkış codex antigravity acp gemini openrouter api anahtarı kota model yedek sağlayıcı", glyph: "key"},
                {key: "voice", title: "Sesli Asistan", subtitle: "Ses motorları, mikrofon algılama ve konuşma tercihleri", keywords: "konuşma sesi ses motoru mikrofon hoparlör uyan uyandırma yankı ses tanıma tts stt", glyph: "mic"},
                {key: "appearance", title: "Görünüm", subtitle: "Tema seçimi, animasyon kalitesi ve küre tercihleri", keywords: "açık koyu tema hareket fps küre animasyon", glyph: "layers"},
                {key: "internet", title: "İnternet", subtitle: "Arama sağlayıcı önceliği, kotalar ve bağlantı ayarları", keywords: "arama ağ brave searxng hava durumu internet", glyph: "globe"},
                {key: "privacy", title: "Gizlilik ve Güvenlik", subtitle: "İzinler, veri saklama tercihleri, çalışma modu koruması ve yerel tanılama", keywords: "yasak yasaklar asla kaldır ekran paylaşımı portal masaüstü izni konum root izin gizlilik geçmiş verileri saklama denetim tanılama", glyph: "shield"},
                {key: "updates", title: "Bileşen Güncellemeleri", subtitle: "Kurulu sürümler, karşılaştırma ve geri dönüş", keywords: "bileşen güncelleme sürüm güncelle güncelleştirme geri dönüş", glyph: "layers"},
                {key: "about", title: "Hakkında", subtitle: "Sürüm bilgisi, uygulama güncellemeleri, lisans ve geri bildirim", keywords: "sürüm lisans uygulama güncellemesi uygulamayı güncelle geri bildirim", glyph: "info"},
                {key: "learning_performance", title: "Öğrenme ve Performans", subtitle: "Otomatik öğrenme, sistem kaynak koruması, bakım ve saklama süreleri", keywords: "öğrenme bellek ram cpu oyun duraklat otomatik sil kalıcı silme bakım ders beceri kaynak tüketimi", glyph: "bulb"}
            ]
            property int currentIndex: 0
            readonly property int count: categories.length
            onCurrentIndexChanged: {
                settings.resetScroll()
                if (currentIndex === 6 && backend.componentUpdates)
                    backend.componentUpdates.populate()
                if (currentIndex === 8 && settings.lrn)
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
                                font.pixelSize: 11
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
                                ActionButton { text: "Kaydet"; onClicked: backend.setAddressName(address.text) }
                            }
                            Text { text: "Kayıtlı konum"; color: theme.textSecondary; font.pixelSize: 12 }
                            RowLayout {
                                Layout.fillWidth: true; spacing: 8
                                SettingInput { id: savedPlace; objectName: "savedLocation"; text: backend.network.savedLocation; placeholderText: "Şehir ve ilçe"; maximumLength: 120; Layout.fillWidth: true }
                                ActionButton { objectName: "saveLocation"; text: "Kaydet"; onClicked: backend.network.saveLocation(savedPlace.text) }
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
                    SurfaceCard {
                        visible: category.currentIndex === 1
                        Layout.fillWidth: true; implicitHeight: connection.implicitHeight + 36
                        ColumnLayout {
                            id: connection
                            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 18; spacing: 12
                            RowLayout {
                                Text {
                                    text: backend.chatProvider === "openai_api"
                                        ? (backend.apiService === "openrouter_free" ? "OpenRouter ücretsiz bağlantısı" : "OpenAI API bağlantısı")
                                        : (backend.chatProvider === "antigravity_acp" ? "Google AI Pro (Gemini · ACP)" : "ChatGPT aboneliği")
                                    color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold
                                }
                                Item { Layout.fillWidth: true }
                                Text {
                                    objectName: "providerTopStatusText"
                                    text: backend.providerHealthState === "auth_pending"
                                        ? (backend.loginVerifying ? "◐ Doğrulanıyor…" : "◐ Doğrulama bekleniyor")
                                        : (backend.providerHibernated
                                            ? "◐ Uykuda · istekte uyanır"
                                            : backend.authenticated
                                            ? (backend.chatProvider === "openai_api" ? "● API bağlı" : (backend.chatProvider === "antigravity_acp" ? "● ACP bağlı" : "● Bağlı"))
                                            : (backend.chatProvider === "openai_api"
                                                ? ((backend.apiService === "openrouter_free" ? backend.integrations.openrouterFreeConfigured : backend.integrations.openaiApiConfigured) ? "○ Anahtar kayıtlı" : "○ Anahtar yok")
                                                : (backend.chatProvider === "antigravity_acp" ? (backend.acpAvailable ? "○ Bağlantı kapalı" : "○ agy kurulu değil") : "○ Oturum yok")))
                                    color: backend.providerHealthState === "auth_pending"
                                        ? theme.warning
                                        : (backend.authenticated ? theme.success : theme.muted)
                                    font.pixelSize: 11
                                }
                            }
                            Repeater {
                                model: typeof setupWizard !== "undefined" ? ["codex", "antigravity_acp"] : []
                                delegate: ProviderCliCard {
                                    required property string modelData
                                    provider: modelData; app: backend; setup: setupWizard; prefix: "settings"
                                }
                            }
                            RowLayout {
                                Layout.fillWidth: true; spacing: 10
                                Text { text: "Sağlayıcı"; color: theme.muted; font.pixelSize: 12 }
                                UiCombo { label: "Sağlayıcı"
                                    id: chatProviderSelector
                                    objectName: "chatProviderSelector"
                                    Layout.fillWidth: true; Layout.preferredWidth: 320
                                    model: ["ChatGPT Aboneliği (Codex)", "API anahtarı (OpenAI ücretli · OpenRouter ücretsiz)", "Google AI Pro (Gemini · Antigravity ACP)"]
                                    enabled: !backend.busy
                                    function syncChatProvider() {
                                        var idx = backend.chatProvider === "openai_api" ? 1 : (backend.chatProvider === "antigravity_acp" ? 2 : 0)
                                        if (currentIndex !== idx) currentIndex = idx
                                    }
                                    Component.onCompleted: syncChatProvider()
                                    onActivated: backend.setChatProvider(currentIndex === 1 ? "openai_api" : (currentIndex === 2 ? "antigravity_acp" : "codex"))
                                    Connections {
                                        target: backend
                                        function onPreferencesChanged() { chatProviderSelector.syncChatProvider() }
                                        function onStateChanged() { chatProviderSelector.syncChatProvider() }
                                    }
                                }
                            }
                            Rectangle {
                                id: activeAccountCard
                                objectName: "activeAccountCard"
                                property bool editingLabel: false
                                Layout.fillWidth: true
                                implicitHeight: activeAccountCol.implicitHeight + 28
                                radius: theme.radius
                                color: theme.surfaceAlt
                                border.color: (backend.providerHealthState === "connected_quota_limited" || backend.providerHealthState === "auth_pending")
                                    ? theme.warning
                                    : (backend.providerHealthState === "failed" ? theme.danger : (backend.authenticated ? theme.border : theme.borderSubtle))
                                Connections {
                                    target: backend
                                    function onStateChanged() {
                                        if (!backend.authenticated || backend.accountIdentityVerified)
                                            activeAccountCard.editingLabel = false
                                    }
                                    function onPreferencesChanged() {
                                        if (!backend.authenticated || backend.accountIdentityVerified)
                                            activeAccountCard.editingLabel = false
                                    }
                                }
                                ColumnLayout {
                                    id: activeAccountCol
                                    anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 14
                                    spacing: 12

                                    // 1. Compact identity header (Codex & Antigravity ACP)
                                    RowLayout {
                                        visible: backend.chatProvider === "codex" || backend.chatProvider === "antigravity_acp"
                                        Layout.fillWidth: true; spacing: 10
                                        Rectangle {
                                            objectName: "accountAvatarCircle"
                                            Layout.preferredWidth: 38; Layout.preferredHeight: 38
                                            Layout.alignment: Qt.AlignVCenter
                                            radius: 19
                                            color: backend.authenticated
                                                ? (backend.accountIdentityVerified ? theme.selectedBg : theme.raised)
                                                : theme.inputBg
                                            border.color: backend.providerHealthState === "connected_usable"
                                                ? theme.success
                                                : ((backend.providerHealthState === "connected_quota_limited" || backend.providerHealthState === "auth_pending")
                                                    ? theme.warning
                                                    : (backend.providerHealthState === "failed" ? theme.danger : theme.border))
                                            border.width: 1
                                            clip: true
                                            Image {
                                                objectName: "accountAvatarImage"
                                                anchors.fill: parent
                                                visible: backend.accountAvatar.length > 0
                                                source: backend.accountAvatar
                                                fillMode: Image.PreserveAspectCrop
                                                asynchronous: true
                                                cache: false
                                            }
                                            Text {
                                                objectName: "accountInitialsText"
                                                anchors.centerIn: parent
                                                visible: backend.accountAvatar.length === 0
                                                text: backend.accountInitials
                                                color: backend.authenticated ? theme.text : theme.muted
                                                font.pixelSize: 14
                                                font.weight: Font.DemiBold
                                            }
                                        }
                                        ColumnLayout {
                                            Layout.fillWidth: true; spacing: 2
                                            RowLayout {
                                                Layout.fillWidth: true; spacing: 6
                                                Text {
                                                    objectName: "accountIdentityText"
                                                    Layout.fillWidth: true
                                                    elide: Text.ElideRight
                                                    textFormat: Text.PlainText
                                                    text: backend.accountDisplayTitle
                                                    color: theme.text
                                                    font.pixelSize: 13
                                                    font.weight: Font.DemiBold
                                                }
                                                Rectangle {
                                                    objectName: "accountVerificationBadge"
                                                    visible: backend.authenticated || backend.providerHibernated
                                                    implicitHeight: 20
                                                    implicitWidth: badgeText.implicitWidth + 12
                                                    radius: 10
                                                    color: backend.accountIdentityVerified ? theme.selectedBg : theme.raised
                                                    border.color: backend.providerHibernated
                                                        ? theme.accent
                                                        : (backend.accountIdentityVerified
                                                            ? theme.success
                                                            : (backend.accountCustomLabel.length > 0 ? theme.warning : theme.border))
                                                    border.width: 1
                                                    Text {
                                                        id: badgeText
                                                        objectName: "accountVerificationBadgeText"
                                                        anchors.centerIn: parent
                                                        textFormat: Text.PlainText
                                                        text: backend.providerHibernated
                                                            ? (backend.accountIdentityVerified ? "Hazır · Uykuda" : "Uykuda")
                                                            : (backend.accountIdentityVerified
                                                                ? "Doğrulandı"
                                                                : (backend.accountCustomLabel.length > 0 ? "Kullanıcı etiketi · Doğrulanmadı" : "Kimlik paylaşılmıyor"))
                                                        color: backend.providerHibernated
                                                            ? theme.accent
                                                            : (backend.accountIdentityVerified
                                                                ? theme.success
                                                                : (backend.accountCustomLabel.length > 0 ? theme.warning : theme.muted))
                                                        font.pixelSize: 10
                                                        font.weight: Font.Medium
                                                    }
                                                }
                                            }
                                            Text {
                                                objectName: "accountPlanText"
                                                Layout.fillWidth: true
                                                elide: Text.ElideRight
                                                textFormat: Text.PlainText
                                                text: {
                                                    if (!backend.authenticated && !backend.providerHibernated) {
                                                        return backend.providerHealthState === "auth_pending"
                                                            ? "Tarayıcı doğrulaması bekleniyor"
                                                            : "Oturum kapalı"
                                                    }
                                                    var parts = []
                                                    if (backend.accountName.length > 0 && backend.accountEmail.length > 0)
                                                        parts.push(backend.accountEmail)
                                                    if (backend.accountPlan.length > 0)
                                                        parts.push(backend.accountPlan)
                                                    if (backend.accountWorkspace.length > 0)
                                                        parts.push(backend.accountWorkspace)
                                                    if (backend.providerHibernated)
                                                        parts.push("İstekte otomatik uyanır")
                                                    return parts.length > 0 ? parts.join(" · ") : "Abonelik aktif"
                                                }
                                                color: theme.textSecondary
                                                font.pixelSize: 11
                                            }
                                        }
                                        ColumnLayout {
                                            Layout.alignment: Qt.AlignVCenter
                                            spacing: 4
                                            RowLayout {
                                                Layout.alignment: Qt.AlignRight
                                                spacing: 8
                                                Text {
                                                    objectName: "accountHealthLabel"
                                                    textFormat: Text.PlainText
                                                    text: backend.providerHealthLabel
                                                    color: backend.providerHealthState === "connected_usable"
                                                        ? theme.success
                                                        : (backend.providerHealthState === "hibernated"
                                                            ? theme.accent
                                                            : ((backend.providerHealthState === "connected_quota_limited" || backend.providerHealthState === "auth_pending")
                                                                ? theme.warning
                                                                : (backend.providerHealthState === "failed" ? theme.danger : theme.muted)))
                                                    font.pixelSize: 11
                                                    font.weight: Font.Medium
                                                }
                                                ActionButton {
                                                    objectName: "compactLogoutButton"
                                                    visible: backend.authenticated && !backend.loginPending
                                                    implicitHeight: 28
                                                    leftPadding: 10; rightPadding: 10
                                                    text: "Çıkış yap"
                                                    quiet: true
                                                    enabled: !backend.busy && !backend.accountTesting
                                                    onClicked: backend.logoutActiveAccount()
                                                }
                                            }
                                        }
                                    }

                                    // Optional local label editor (only when verified email/name is unavailable)
                                    ColumnLayout {
                                        objectName: "accountLabelSection"
                                        visible: (backend.chatProvider === "codex" || backend.chatProvider === "antigravity_acp")
                                            && backend.authenticated && !backend.accountIdentityVerified
                                        Layout.fillWidth: true
                                        spacing: 6
                                        RowLayout {
                                            visible: !activeAccountCard.editingLabel
                                            Layout.fillWidth: true; spacing: 8
                                            ActionButton {
                                                objectName: "editAccountLabelButton"
                                                implicitHeight: 28
                                                text: backend.accountCustomLabel.length > 0 ? "Etiketi düzenle" : "Hesap etiketi ekle"
                                                quiet: true
                                                onClicked: {
                                                    accountLabelInput.text = backend.accountCustomLabel
                                                    activeAccountCard.editingLabel = true
                                                    accountLabelInput.forceActiveFocus()
                                                }
                                            }
                                            ActionButton {
                                                objectName: "clearAccountLabelButton"
                                                visible: backend.accountCustomLabel.length > 0
                                                implicitHeight: 28
                                                text: "Etiketi temizle"
                                                quiet: true
                                                onClicked: backend.setAccountLabel("")
                                            }
                                            Item { Layout.fillWidth: true }
                                        }
                                        RowLayout {
                                            visible: activeAccountCard.editingLabel
                                            Layout.fillWidth: true; spacing: 8
                                            SettingInput {
                                                id: accountLabelInput
                                                objectName: "accountLabelInput"
                                                Layout.fillWidth: true
                                                maximumLength: 64
                                                placeholderText: "Yerel etiket (ör. Kişisel Google hesabım)"
                                                onAccepted: {
                                                    backend.setAccountLabel(text)
                                                    activeAccountCard.editingLabel = false
                                                }
                                            }
                                            ActionButton {
                                                objectName: "saveAccountLabelButton"
                                                text: "Kaydet"
                                                primary: true
                                                onClicked: {
                                                    backend.setAccountLabel(accountLabelInput.text)
                                                    activeAccountCard.editingLabel = false
                                                }
                                            }
                                            ActionButton {
                                                objectName: "cancelAccountLabelButton"
                                                text: "Vazgeç"
                                                quiet: true
                                                onClicked: activeAccountCard.editingLabel = false
                                            }
                                        }
                                    }

                                    // 2. Remaining quota & reset time (official live data only)
                                    RowLayout {
                                        visible: (backend.chatProvider === "codex" || backend.chatProvider === "antigravity_acp")
                                            && backend.authenticated
                                            && (backend.accountQuotaSummary.length > 0 || backend.quota.length > 0)
                                        Layout.fillWidth: true; spacing: 10
                                        Text {
                                            text: "Kota"
                                            color: theme.muted; font.pixelSize: 12
                                            Layout.alignment: Qt.AlignTop
                                            Layout.preferredWidth: 74
                                        }
                                        Text {
                                            objectName: "accountQuotaText"
                                            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                            text: backend.accountQuotaSummary.length > 0 ? backend.accountQuotaSummary : backend.quota
                                            color: backend.providerHealthState === "connected_quota_limited" ? theme.warning : theme.textSecondary
                                            font.pixelSize: 12
                                        }
                                    }

                                    // OpenAI API key controls (when OpenAI API provider is selected)
                                    ColumnLayout {
                                        id: apiKeyCard
                                        readonly property bool freeApi: backend.apiService === "openrouter_free"
                                        readonly property bool keySaved: freeApi ? backend.integrations.openrouterFreeConfigured : backend.integrations.openaiApiConfigured
                                        readonly property string keyService: freeApi ? "openrouter-free" : "openai-api"
                                        visible: backend.chatProvider === "openai_api"
                                        Layout.fillWidth: true; spacing: 10
                                        Text { text: "API servisi"; color: theme.muted; font.pixelSize: 12 }
                                        UiCombo { label: "API servisi"
                                            objectName: "apiServiceSelector"
                                            Layout.fillWidth: true; Layout.preferredWidth: 320
                                            model: ["OpenAI API (ücretli)", "OpenRouter (yalnız ücretsiz modeller)"]
                                            enabled: !backend.busy
                                            currentIndex: apiKeyCard.freeApi ? 1 : 0
                                            onActivated: {
                                                backend.setApiService(currentIndex === 1 ? "openrouter_free" : "openai")
                                                currentIndex = Qt.binding(function() { return apiKeyCard.freeApi ? 1 : 0 })
                                            }
                                        }
                                        Rectangle {
                                            objectName: "freeProviderInfoBox"
                                            visible: apiKeyCard.freeApi
                                            Layout.fillWidth: true
                                            implicitHeight: freeInfoCol.implicitHeight + 18
                                            radius: 8
                                            color: theme.surfaceAlt
                                            border.width: 1
                                            border.color: theme.borderSubtle
                                            ColumnLayout {
                                                id: freeInfoCol
                                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                                                spacing: 4
                                                Text {
                                                    objectName: "freeProviderStatusText"
                                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                                    text: "Desteklenen ücretsiz sağlayıcı: " + (backend.freeProviderSummary.provider_name || "OpenRouter (yalnız :free modelleri)") + " · Durum: " + (backend.freeProviderSummary.connection_status || "")
                                                    color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold
                                                }
                                                Text {
                                                    objectName: "freeProviderLimitsText"
                                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                                    text: "Kullanım limitleri: " + (backend.freeProviderSummary.limits || "")
                                                    color: theme.textSecondary; font.pixelSize: 11
                                                }
                                                Text {
                                                    objectName: "freeProviderTasksText"
                                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                                    text: "Uygun görevler: " + (backend.freeProviderSummary.suitable_tasks || "") + " " + (backend.freeProviderSummary.restricted_tasks || "")
                                                    color: theme.textSecondary; font.pixelSize: 11
                                                }
                                                Text {
                                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                                    text: (backend.freeProviderSummary.privacy || "") + " Anahtar: openrouter.ai/keys"
                                                    color: theme.muted; font.pixelSize: 11
                                                }
                                                UiCheck {
                                                    objectName: "freeQuotaSaverCheck"
                                                    text: "Hafif sohbet ve özetlerde kota tasarrufu için ücretsiz modeli isteğe bağlı kullan (birincil tercih korunur)"
                                                    checked: backend.freeQuotaSaverEnabled
                                                    enabled: apiKeyCard.keySaved
                                                    onToggled: backend.setFreeQuotaSaverEnabled(checked)
                                                }
                                            }
                                        }
                                        UiCheck {
                                            objectName: "openaiApiAutoConnectCheck"
                                            text: "Açılışta API bağlantısını otomatik kur"
                                            checked: backend.openaiApiAutoConnect
                                            onToggled: backend.setOpenAiApiAutoConnect(checked)
                                        }
                                        Text { Layout.fillWidth: true; wrapMode: Text.Wrap; text: (apiKeyCard.freeApi ? "OpenRouter" : "OpenAI API") + " anahtarı (güvenli kimlik deposunda saklanır)"; color: theme.textSecondary; font.pixelSize: 12 }
                                        SettingInput {
                                            id: openaiApiKey
                                            objectName: "openaiApiKeyInput"
                                            Layout.fillWidth: true
                                            maximumLength: 512
                                            echoMode: TextInput.Password
                                            placeholderText: apiKeyCard.keySaved ? "Yeni anahtar gir (mevcut anahtar güvenli depoda kayıtlı)" : (apiKeyCard.freeApi ? "OpenRouter anahtarı (sk-or-...)" : "OpenAI API anahtarı (sk-...)")
                                            selectByMouse: true
                                        }
                                        Flow {
                                            Layout.fillWidth: true; spacing: 8
                                            ActionButton {
                                                objectName: "saveOpenAiApiKeyButton"
                                                text: "Anahtarı güvenli kaydet"
                                                enabled: !backend.integrations.busy && openaiApiKey.text.length > 0
                                                onClicked: { backend.integrations.saveKey(apiKeyCard.keyService, openaiApiKey.text); openaiApiKey.clear() }
                                            }
                                            ActionButton {
                                                objectName: "connectOpenAiApiButton"
                                                text: "Bağlan ve modelleri doğrula"
                                                primary: true
                                                enabled: apiKeyCard.keySaved && !backend.busy && !backend.integrations.busy
                                                onClicked: backend.connectOpenAiApi()
                                            }
                                            ActionButton {
                                                objectName: "disconnectOpenAiApiButton"
                                                text: "Bağlantıyı kapat"
                                                quiet: true
                                                enabled: backend.serviceReady || backend.authenticated
                                                onClicked: backend.disconnectOpenAiApi()
                                            }
                                            ActionButton {
                                                objectName: "clearOpenAiApiKeyButton"
                                                text: "Anahtarı kaldır"
                                                quiet: true
                                                enabled: apiKeyCard.keySaved && !backend.integrations.busy && !backend.busy
                                                onClicked: { backend.disconnectOpenAiApi(); backend.integrations.clearKey(apiKeyCard.keyService) }
                                            }
                                        }
                                        Text { visible: text.length > 0; Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12; text: backend.integrations.status }
                                        Text {
                                            visible: backend.openaiSpendUnknown && !apiKeyCard.freeApi
                                            Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.danger; font.pixelSize: 12
                                            text: "Harcama kaydı bozulup yenilendi. Önceki harcama bilinmediği için ücretli istekler durduruldu. Devam edersen harcama sıfırdan sayılır (bütçe sınırı: " + backend.openaiBudgetDisplay + ")."
                                        }
                                        ActionButton {
                                            objectName: "acceptUnknownSpendButton"
                                            visible: backend.openaiSpendUnknown && !apiKeyCard.freeApi
                                            text: "Harcamayı sıfırdan say"
                                            quiet: true
                                            onClicked: backend.acceptUnknownOpenAiSpend()
                                        }
                                        Text { objectName: "openaiRecommendedModel"; Layout.fillWidth: true; visible: text.length > 0; wrapMode: Text.WordWrap; color: theme.textSecondary; font.pixelSize: 12; text: backend.openaiRecommendedModel }
                                    }

                                    // 3. Model & Reasoning selectors (integrated into the compact card)
                                    Rectangle {
                                        visible: backend.authenticated || backend.chatProvider === "openai_api"
                                        Layout.fillWidth: true; implicitHeight: 1; color: theme.borderSubtle
                                    }
                                    GridLayout {
                                        visible: backend.authenticated || backend.chatProvider === "openai_api"
                                        Layout.fillWidth: true
                                        columns: 2
                                        columnSpacing: 10
                                        rowSpacing: 8
                                        Text { text: "Model"; color: theme.muted; font.pixelSize: 12; Layout.preferredWidth: 74 }
                                        UiCombo { label: "Model"
                                            id: chatModelSelector
                                            Layout.fillWidth: true
                                            objectName: "chatModelSelector"; model: backend.models; textRole: "name"; valueRole: "id"
                                            enabled: backend.authenticated && !backend.busy && count > 0
                                            function syncSelectedModel() {
                                                var idx = indexOfValue(backend.selectedModel)
                                                if (currentIndex !== idx) currentIndex = idx
                                            }
                                            Component.onCompleted: syncSelectedModel()
                                            onCountChanged: syncSelectedModel()
                                            onActivated: function(idx) {
                                                var picked = valueAt(idx)
                                                if (picked !== undefined && picked !== null && String(picked).length > 0)
                                                    backend.selectModel(String(picked))
                                            }
                                            Connections {
                                                target: backend
                                                function onStateChanged() { chatModelSelector.syncSelectedModel() }
                                                function onPreferencesChanged() { chatModelSelector.syncSelectedModel() }
                                            }
                                        }
                                        Text { text: "Akıl yürütme"; color: theme.muted; font.pixelSize: 12; Layout.preferredWidth: 74 }
                                        UiCombo { label: "Akıl yürütme"
                                            id: chatEffortSelector
                                            Layout.fillWidth: true
                                            objectName: "chatEffortSelector"
                                            model: [
                                                { id: "", name: "Varsayılan" },
                                                { id: "low", name: "Düşük (Hızlı)" },
                                                { id: "medium", name: "Orta (Dengeli)" },
                                                { id: "high", name: "Yüksek (Derin)" }
                                            ]
                                            textRole: "name"; valueRole: "id"
                                            enabled: !backend.busy
                                            function syncEffort() {
                                                var idx = indexOfValue(backend.selectedEffort)
                                                if (idx >= 0 && currentIndex !== idx) currentIndex = idx
                                            }
                                            Component.onCompleted: syncEffort()
                                            onActivated: function(idx) {
                                                var picked = valueAt(idx)
                                                if (picked !== undefined && picked !== null)
                                                    backend.setSelectedEffort(String(picked))
                                            }
                                            Connections {
                                                target: backend
                                                function onStateChanged() { chatEffortSelector.syncEffort() }
                                                function onPreferencesChanged() { chatEffortSelector.syncEffort() }
                                            }
                                        }
                                    }

                                    // 4. Inline login / authorization-code verification banner (visible only while auth is pending)
                                    Rectangle {
                                        objectName: "providerLoginBanner"
                                        Layout.fillWidth: true
                                        implicitHeight: providerLoginCol.implicitHeight + 22
                                        radius: theme.radiusControl
                                        color: theme.inputBg
                                        border.color: backend.loginCodeRequired ? theme.accent : theme.border
                                        visible: (backend.loginAvailable || (backend.chatProvider === "antigravity_acp" && backend.loginPending))
                                            && (backend.chatProvider === "codex" || backend.chatProvider === "antigravity_acp")
                                        ColumnLayout {
                                            id: providerLoginCol
                                            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 11
                                            spacing: 10
                                            RowLayout {
                                                Layout.fillWidth: true; spacing: 8
                                                Text {
                                                    objectName: "providerLoginInstructionText"
                                                    Layout.fillWidth: true
                                                    wrapMode: Text.WordWrap
                                                    textFormat: Text.PlainText
                                                    text: backend.chatProvider === "antigravity_acp"
                                                        ? (backend.loginVerifying
                                                            ? "Doğrulama kodu Google ile doğrulanıyor…"
                                                            : (backend.loginCodeRequired
                                                                ? (backend.loginBrowserOpened
                                                                    ? "Tarayıcı açıldı. Google hesabınla giriş yaptıktan sonra aldığın doğrulama kodunu aşağıya yapıştır."
                                                                    : "Tarayıcıda Google hesabınla giriş yaptıktan sonra aldığın doğrulama kodunu aşağıya yapıştır.")
                                                                : (backend.loginFlowState === "reconnecting"
                                                                    ? "Google hesabı doğrulandı. Bağlantı yenileniyor…"
                                                                    : "Google giriş bağlantısı hazırlanıyor…")))
                                                        : (backend.loginBrowserOpened
                                                            ? "Tarayıcı açıldı. ChatGPT hesabınla girişi tamamla."
                                                            : "Tarayıcıda ChatGPT hesabına giriş yap.")
                                                    color: theme.text; font.pixelSize: 12; lineHeight: 1.35
                                                }
                                                ActionButton {
                                                    objectName: "openLoginBrowserButton"
                                                    text: backend.loginBrowserOpened ? "Tarayıcıda tekrar aç ↗" : "Tarayıcıda aç ↗"
                                                    primary: !backend.loginCodeRequired
                                                    visible: backend.loginAvailable
                                                    enabled: backend.loginAvailable && !backend.loginVerifying
                                                    onClicked: backend.openLogin()
                                                }
                                                ActionButton {
                                                    objectName: "cancelLoginButton"
                                                    text: "İptal"
                                                    quiet: true
                                                    enabled: backend.loginPending || backend.loginAvailable
                                                    onClicked: { acpAuthCodeInput.clear(); backend.cancelLogin() }
                                                }
                                            }
                                            ColumnLayout {
                                                objectName: "acpAuthCodeSection"
                                                visible: backend.chatProvider === "antigravity_acp" && backend.loginCodeRequired
                                                Layout.fillWidth: true
                                                spacing: 6
                                                Text {
                                                    text: "Google doğrulama kodu"
                                                    color: theme.textSecondary; font.pixelSize: 12; font.weight: Font.Medium
                                                }
                                                RowLayout {
                                                    Layout.fillWidth: true; spacing: 8
                                                    SettingInput {
                                                        id: acpAuthCodeInput
                                                        objectName: "acpAuthCodeInput"
                                                        Layout.fillWidth: true
                                                        maximumLength: 4096
                                                        echoMode: TextInput.Password
                                                        enabled: backend.loginCodeRequired && !backend.loginVerifying
                                                        placeholderText: "Doğrulama kodunu veya yönlendirme URL'sini yapıştır"
                                                        onAccepted: {
                                                            if (backend.loginCodeRequired && !backend.loginVerifying && text.trim().length > 0) {
                                                                var submitted = text
                                                                clear()
                                                                backend.submitLoginCode(submitted)
                                                            }
                                                        }
                                                    }
                                                    ActionButton {
                                                        id: submitAcpAuthCodeButton
                                                        objectName: "submitAcpAuthCodeButton"
                                                        text: backend.loginVerifying ? "Doğrulanıyor…" : "Doğrula ve bağlan"
                                                        primary: true
                                                        enabled: backend.loginCodeRequired && !backend.loginVerifying && acpAuthCodeInput.text.trim().length > 0
                                                        onClicked: {
                                                            var submitted = acpAuthCodeInput.text
                                                            acpAuthCodeInput.clear()
                                                            backend.submitLoginCode(submitted)
                                                        }
                                                    }
                                                }
                                                Connections {
                                                    target: backend
                                                    function onStateChanged() {
                                                        if (!backend.loginCodeRequired && acpAuthCodeInput.text.length > 0)
                                                            acpAuthCodeInput.clear()
                                                    }
                                                }
                                            }
                                        }
                                    }

                                    // 5. Main actions: signed in -> ONLY "Hesap değiştir" & "Bağlantıyı test et"; signed out -> ONLY "Giriş yap"
                                    RowLayout {
                                        visible: (backend.chatProvider === "codex" || backend.chatProvider === "antigravity_acp") && !backend.loginPending
                                        Layout.fillWidth: true; spacing: 8
                                        ActionButton {
                                            objectName: "signInAccountButton"
                                            visible: !backend.authenticated && !backend.providerHibernated
                                            text: "Giriş yap"
                                            primary: true
                                            enabled: !backend.busy && !backend.accountTesting && (backend.chatProvider !== "antigravity_acp" || backend.acpAvailable)
                                            onClicked: backend.signInActiveAccount()
                                        }
                                        ActionButton {
                                            objectName: "switchAccountButton"
                                            visible: backend.authenticated || backend.providerHibernated
                                            text: "Hesap değiştir"
                                            quiet: true
                                            enabled: !backend.busy && !backend.accountTesting && (backend.chatProvider !== "antigravity_acp" || backend.acpAvailable)
                                            onClicked: backend.switchActiveAccount()
                                        }
                                        ActionButton {
                                            objectName: "testAccountConnectionButton"
                                            visible: backend.authenticated || backend.providerHibernated
                                            text: backend.accountTesting ? "Test ediliyor…" : "Bağlantıyı test et"
                                            quiet: true
                                            enabled: !backend.busy && !backend.accountTesting && (backend.chatProvider !== "antigravity_acp" || backend.acpAvailable)
                                            onClicked: backend.testAccountConnection()
                                        }
                                        Item { Layout.fillWidth: true }
                                    }

                                    // 6. Compact usability test result / error line
                                    Text {
                                        objectName: "accountTestResultText"
                                        visible: backend.accountTestMessage.length > 0 && (backend.chatProvider === "codex" || backend.chatProvider === "antigravity_acp")
                                        Layout.fillWidth: true
                                        text: backend.accountTestMessage
                                        textFormat: Text.PlainText
                                        wrapMode: Text.WordWrap
                                        color: backend.accountTestState === "ok"
                                            ? theme.success
                                            : (backend.accountTestState === "quota_limited"
                                                ? theme.warning
                                                : (backend.accountTestState === "testing" ? theme.textSecondary : theme.danger))
                                        font.pixelSize: 12
                                        lineHeight: 1.35
                                    }
                                    Text {
                                        objectName: "accountAuthErrorText"
                                        visible: backend.errorMessage.length > 0
                                            && backend.errorMessage !== backend.accountTestMessage
                                            && (backend.chatProvider === "codex" || backend.chatProvider === "antigravity_acp")
                                        Layout.fillWidth: true
                                        text: backend.errorMessage
                                        textFormat: Text.PlainText
                                        wrapMode: Text.WordWrap
                                        color: theme.danger
                                        font.pixelSize: 12
                                        lineHeight: 1.35
                                    }
                                }
                            }
                            Text { objectName: "modelWarning"; Layout.fillWidth: true; visible: text.length > 0; wrapMode: Text.WordWrap; textFormat: Text.PlainText; text: backend.modelWarning; color: theme.warning }
                            Rectangle {
                                id: autoFallbackCard
                                objectName: "autoFallbackCard"
                                Layout.fillWidth: true
                                radius: 12
                                color: theme.surfaceAlt
                                border.color: theme.border
                                implicitHeight: autoFallbackCol.implicitHeight + 24
                                ColumnLayout {
                                    id: autoFallbackCol
                                    anchors.fill: parent
                                    anchors.margins: 12
                                    spacing: 8
                                    UiCheck {
                                        objectName: "autoFallbackToggle"
                                        text: "Kota dolunca otomatik yedek sağlayıcıya geç (isteğe bağlı)"
                                        checked: backend.autoFallbackEnabled
                                        onToggled: backend.setAutoFallbackEnabled(checked)
                                    }
                                    Text {
                                        objectName: "autoFallbackStatusText"
                                        visible: backend.autoFallbackStatusText.length > 0
                                        Layout.fillWidth: true
                                        wrapMode: Text.WordWrap
                                        textFormat: Text.PlainText
                                        text: backend.autoFallbackStatusText
                                        color: theme.accent
                                        font.pixelSize: 11
                                    }
                                    ColumnLayout {
                                        objectName: "autoFallbackOptions"
                                        visible: backend.autoFallbackEnabled
                                        Layout.fillWidth: true
                                        spacing: 8
                                        Text {
                                            Layout.fillWidth: true
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                            text: "Öncelik sırası (1–3 arası doğrudan seçin; çakışan öncelikler otomatik yer değiştirir. Kotası müsait ilk sağlayıcı seçilir; ücretli API, sırası ne olursa olsun ancak kullanılabilir aboneliklerin tamamı tükenince seçilir ve bir abonelik yenilenince bırakılır; değişiklik yapan işlemler tekrarlanmaz):"
                                            color: theme.textSecondary
                                            font.pixelSize: 11
                                            lineHeight: 1.3
                                        }
                                        Repeater {
                                            model: backend.autoFallbackOrder
                                            delegate: RowLayout {
                                                required property var modelData
                                                required property int index
                                                Layout.fillWidth: true
                                                spacing: 10
                                                UiCombo { label: "Yedek sağlayıcı sırası"
                                                    objectName: "fallbackPriority_" + modelData
                                                    implicitWidth: 68
                                                    implicitHeight: 30
                                                    model: ["1", "2", "3"]
                                                    currentIndex: index
                                                    onActivated: function(selIndex) {
                                                        backend.setAutoFallbackProviderPriority(modelData, selIndex + 1)
                                                    }
                                                }
                                                Text {
                                                    Layout.fillWidth: true
                                                    textFormat: Text.PlainText
                                                    wrapMode: Text.WordWrap
                                                    text: modelData === "codex"
                                                        ? "ChatGPT (Codex · varsayılan model)"
                                                        : (modelData === "antigravity_acp"
                                                            ? "Google AI Pro (Gemini 4 Hydrogen)"
                                                            : (backend.apiService === "openrouter_free" ? "OpenRouter (yalnız ücretsiz modeller)" : "OpenAI API (Ücretli · ayrı izin gerekir)"))
                                                    color: theme.text
                                                    font.pixelSize: 12
                                                }
                                            }
                                        }
                                        UiCheck {
                                            objectName: "autoFallbackPaidApiToggle"
                                            enabled: backend.openaiBudgetValid
                                            text: backend.openaiBudgetValid
                                                ? ("Ücretli OpenAI API'ye otomatik geçişe ayrı izin ver (bütçe sınırı: " + backend.openaiBudgetDisplay + ")")
                                                : "Ücretli OpenAI API'ye otomatik geçiş kapalı (geçerli bütçe sınırı tanımlı değil)"
                                            checked: backend.autoFallbackAllowPaidApi
                                            onToggled: backend.setAutoFallbackAllowPaidApi(checked)
                                        }
                                    }
                                }
                            }
                            UiCheck { id: accountDetails; objectName: "accountDetails"; text: "Teknik ayrıntılar"; checked: false }
                            ColumnLayout {
                                objectName: "accountTechnicalDetailsSection"
                                Layout.fillWidth: true; visible: accountDetails.checked; spacing: 8
                                UiCheck {
                                    visible: backend.chatProvider === "codex" && backend.canRememberSession
                                    text: "ChatGPT oturumunu sistem anahtarlığında hatırla ve açılışta bağlan"
                                    checked: backend.rememberSession
                                    onToggled: backend.setRememberSession(checked)
                                }
                                Text {
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    text: "Sağlayıcılar birbirinden tamamen ayrıdır; otomatik hesap döndürme yapılmaz. Sağlayıcı geçişi yalnız otomatik yedekleme açıksa olur ve sohbette bildirilir; ücretli API'ye geçiş ayrıca izin ve bütçe sınırı ister. Doğrulama kodları kaydedilmez ve günlüğe yazılmaz."
                                    color: theme.muted; font.pixelSize: theme.fontSmall; lineHeight: 1.35
                                }
                                Text {
                                    objectName: "accountLimitationText"
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    visible: backend.accountLimitation.length > 0
                                    text: backend.accountLimitation
                                    color: theme.subtle; font.pixelSize: theme.fontSmall; lineHeight: 1.3
                                }
                                Text { Layout.fillWidth: true; text: "Durum: " + backend.status; wrapMode: Text.WordWrap; textFormat: Text.PlainText; color: theme.textSecondary; font.pixelSize: 11 }
                                Text { objectName: "modelDiagnostics"; Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText; text: backend.modelDiagnostics; color: theme.textSecondary; font.pixelSize: 11 }
                                Text { text: "Model değişimi yeni sohbet açar."; color: theme.muted; font.pixelSize: 11 }
                                Text { text: "OpenAI ses tanıma API · Abonelikten ayrı"; color: theme.textSecondary; font.pixelSize: 12 }
                                SettingInput { id: sttKey; maximumLength: 512; objectName: "sttApiKeyInput"; Layout.fillWidth: true; echoMode: TextInput.Password; placeholderText: "OpenAI API anahtarı · ChatGPT aboneliğinden ayrıdır"; selectByMouse: true }
                                Flow {
                                    Layout.fillWidth: true; spacing: 8
                                    ActionButton { text: "Anahtarı güvenli kaydet"; enabled: !backend.integrations.busy && sttKey.text.length > 0; onClicked: { backend.integrations.saveKey("openai-stt",sttKey.text); sttKey.clear() } }
                                    ActionButton { text: "API anahtarını kaldır"; quiet: true; enabled: backend.integrations.sttConfigured && !backend.integrations.busy; onClicked: backend.integrations.clearKey("openai-stt") }
                                }
                                Text { Layout.fillWidth: true; wrapMode: Text.Wrap; color: theme.muted; font.pixelSize: 11; text: backend.integrations.status + "\nÜcretli ses tanıma her kayıt için onay ister." }
                            }
                        }
                    }

                    // 2. Sesli Asistan
                    VoiceSettings { visible: category.currentIndex === 2; Layout.fillWidth: true }

                    // 3. Görünüm
                    SurfaceCard {
                        objectName: "appearanceSettings"; visible: category.currentIndex === 3
                        Layout.fillWidth: true; implicitHeight: appearanceCol.implicitHeight + 36
                        ColumnLayout {
                            id: appearanceCol
                            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 18; spacing: 12
                            Text { text: "Tema ve arayüz görünümü"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                            Text { text: "Tema"; color: theme.textSecondary; font.pixelSize: 12 }
                            UiCombo {
                                id: themeSelector
                                objectName: "themeSelector"
                                Accessible.name: "Tema seçimi"
                                Layout.fillWidth: true
                                model: ["Obsidian Black (Varsayılan)", "Classic Blue", "Kumtaşı (Açık)"]
                                function syncTheme() {
                                    var idx = backend.themeName === "classic_blue" ? 1 : backend.themeName === "sandstone" ? 2 : 0
                                    if (currentIndex !== idx) currentIndex = idx
                                }
                                Component.onCompleted: syncTheme()
                                onActivated: backend.setThemeName(currentIndex === 1 ? "classic_blue" : currentIndex === 2 ? "sandstone" : "obsidian")
                                Connections {
                                    target: backend
                                    function onPreferencesChanged() { themeSelector.syncTheme() }
                                }
                            }
                            Text {
                                Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12
                                text: "Tema değişikliği yeniden başlatma gerekmeden anında tüm menülere, sohbet kartlarına ve ayarlara uygulanır."
                            }
                            Text { text: "Performans profili"; color: theme.textSecondary; font.pixelSize: 13; font.weight: Font.Medium; Layout.topMargin: 4 }
                            UiCombo {
                                objectName: "performanceProfile"
                                readonly property var names: ["auto", "low", "balanced", "high"]
                                label: "Performans profili"; Layout.fillWidth: true
                                model: ["Otomatik (önerilen)", "Düşük · az bellek ve işlemci", "Dengeli", "Yüksek · en akıcı"]
                                currentIndex: Math.max(0, names.indexOf(backend.performanceProfile))
                                onActivated: backend.setPerformanceProfile(names[currentIndex])
                            }
                            Text {
                                Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText
                                text: backend.performanceSuggestion + ". Düşük profilde görünüm, beceriler, öğrenme ve koruma aynı kalır; küçük ses modeli kullanılır, yardımcı süreçler daha çabuk kapanır ve animasyon yavaşlar."
                            }
                            Text { text: "Animasyon ve küre"; color: theme.textSecondary; font.pixelSize: 13; font.weight: Font.Medium; Layout.topMargin: 4 }
                            UiCombo { label: "Animasyon ve küre"; Layout.fillWidth: true; model: ["Düşük animasyon · 15 FPS hedef", "Dengeli · 30 FPS hedef", "Akıcı · 60 FPS hedef"]; currentIndex: backend.animationQuality; onActivated: backend.setAnimationQuality(currentIndex) }
                            UiCheck { objectName: "reduceMotion"; text: "Hareketi azalt"; checked: backend.reducedMotion; onToggled: backend.setReducedMotion(checked) }
                            UiCheck { objectName: "pauseOrb"; text: "Küre animasyonunu durdur"; checked: backend.orbPaused; onToggled: backend.setOrbPaused(checked) }
                        }
                    }

                    // 4. İnternet
                    ColumnLayout {
                        visible: category.currentIndex === 4; Layout.fillWidth: true
                        NetworkSettings { Layout.fillWidth: true }
                    }

                    // 5. Gizlilik ve Güvenlik
                    ColumnLayout {
                        id: privacySecurityPage
                        objectName: "privacySecurityPage"
                        visible: category.currentIndex === 5
                        Layout.fillWidth: true
                        spacing: 10

                        SurfaceCard {
                            Layout.fillWidth: true
                            implicitHeight: privacyCol.implicitHeight + 36
                            ColumnLayout {
                                id: privacyCol
                                objectName: "privacySettings"
                                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                                anchors.margins: 18
                                spacing: 10

                                Text { text: "Veri saklama ve hafıza izinleri"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                                UiCheck { objectName: "useMemory"; text: "Kalıcı hafızayı kullan"; checked: backend.memory.enabled; enabled: backend.memory.ready && !backend.memory.busy && !backend.busy; onToggled: backend.memory.configure(checked,backend.memory.historyEnabled,backend.memory.voiceEnabled) }
                                UiCheck { objectName: "saveHistory"; text: "Konuşma geçmişini bu cihazda sakla"; checked: backend.memory.historyEnabled; enabled: backend.memory.ready && !backend.memory.busy && !backend.busy; onToggled: backend.memory.configure(backend.memory.enabled,checked,backend.memory.voiceEnabled) }
                                UiCheck { objectName: "saveVoiceText"; text: "Sesli konuşmaların metnini de sakla"; checked: backend.memory.voiceEnabled; enabled: backend.memory.ready && !backend.memory.busy && !backend.busy; onToggled: backend.memory.configure(backend.memory.enabled,backend.memory.historyEnabled,checked) }
                                ActionButton { text: "Yerel kayıtları görüntüle ve yönet"; quiet: true; onClicked: settings.expandGeneralSection("memory") }

                                Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; Layout.topMargin: 2; Layout.bottomMargin: 2 }

                                Text { text: "Paylaşım ve konum izinleri"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                                UiCheck { objectName: "shareMetrics"; text: "Sistem ölçümlerinin sayısal özetini modele gönder"; checked: backend.shareMetrics; onToggled: backend.setShareMetrics(checked) }
                                UiCheck { objectName: "allowScreenSharing"; text: "KDE izniyle ekran paylaşımını kullan"; checked: backend.screenSharingAllowed; onToggled: backend.setScreenSharingAllowed(checked) }
                                UiCheck { objectName: "allowDesktopNotifications"; text: "Uzun görev bitince yerel masaüstü bildirimi gönder (hassas içerik gösterilmez)"; checked: backend.desktopNotifications; onToggled: backend.setDesktopNotifications(checked) }
                                UiCheck { objectName: "allowLocationUse"; text: "Hava durumu için kayıtlı veya seçtiğim konumu kullan"; checked: backend.network.locationUseAllowed; onToggled: backend.network.setLocationUseAllowed(checked) }
                                UiCheck { text: "İsteğim üzerine yaklaşık cihaz konumunu sor"; checked: backend.network.autoLocation; onToggled: backend.network.setAutoLocation(checked) }
                                Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12; text: "Konum yalnızca Kaydet dediğinde kalıcı saklanır; Genel → Kişisel tercihler bölümünden silinebilir. Geçmişi veya hafızayı kapatmak mevcut kayıtları silmez. Ses dosyası kaydedilmez. Pasif ekran izlemesinde değişen görüntüler en sık 15 saniyede bir gönderilir; otonom masaüstü işlemlerinde ise yalnızca gerektiğinde anlık taze kare yakalanır. Paylaşımı durdurmak erişimi keser." }

                                Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; Layout.topMargin: 2; Layout.bottomMargin: 2 }

                                Text { text: "Güvenlik ve çalışma modu korumaları"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                                Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12; text: "Sadece Öneri modu salt okunurdur ve hiçbir sistem değişikliği yapmaz. Tam Yetki modunda güvenli uygulama açma doğrudan yürütülür; paket işlemleri, pencere kapatma ve kritik sistem işlemleri her zaman ayrı açık onay ile sistem yetkilendirmesi (Polkit) ister. Şifren Yaver’e veya modele aktarılmaz." }

                                Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; Layout.topMargin: 2; Layout.bottomMargin: 2 }

                                Text { text: "Fiziksel masaüstü kontrolü (KDE Uzaktan Denetim)"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                                Text {
                                    objectName: "portalInputStatusText"
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    color: backend.agent.portalInputActive ? theme.accent : theme.muted
                                    font.pixelSize: 12
                                    text: backend.agent.portalInputStatus
                                }
                                Flow {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    ActionButton {
                                        objectName: "requestPortalInputBtn"
                                        text: backend.agent.portalInputPending ? "Portal onayı bekleniyor…" : "KDE Portal kontrol izni iste"
                                        enabled: backend.mode === "Root" && !backend.agent.portalInputActive && !backend.agent.portalInputPending
                                        onClicked: backend.agent.requestPortalInput()
                                    }
                                    ActionButton {
                                        objectName: "stopPortalInputBtn"
                                        text: "Kontrolü durdur"
                                        quiet: true
                                        enabled: backend.agent.portalInputActive || backend.agent.portalInputPending
                                        onClicked: backend.stopDesktopControl()
                                    }
                                    ActionButton {
                                        objectName: "forgetPortalPermissionsBtn"
                                        text: "Kayıtlı KDE izinlerini unut"
                                        quiet: true
                                        consent: true
                                        onClicked: backend.forgetPortalPermissions()
                                    }
                                }
                                Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 11; text: "Fiziksel fare/klavye kontrolü yalnızca Tam Yetki modunda ve KDE Uzaktan Denetim onayınla açılır; doğrudan sistem girişi atlatılmaz ve parola veya yetkilendirme pencerelerinde otomatik olarak engellenir." }

                                Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; Layout.topMargin: 2; Layout.bottomMargin: 2 }

                                Text { text: "MK v1 · Masaüstü kontrolü"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                                UiSwitch {
                                    objectName: "desktopEnginePermissionSwitch"
                                    text: "Masaüstü kontrolü"
                                    checked: Boolean(backend.desktopEnginePermissionEnabled)
                                    onToggled: backend.setDesktopEnginePermission(checked)
                                }
                                Text {
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    color: theme.muted
                                    font.pixelSize: 12
                                    text: "Bu kalıcı bir KWin iznidir: motorun ekranı görmesi ve fare/klavye kullanması için bir .desktop kaydı eklenir. Kendiliğinden açılmaz; anahtarı kapattığında kayıt silinir ve çalışan motor hemen durdurulur."
                                }
                                Text {
                                    objectName: "desktopEngineBuildStatusText"
                                    visible: Boolean(backend.desktopEngineBuildMessage && backend.desktopEngineBuildMessage.length > 0)
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    textFormat: Text.PlainText
                                    color: backend.desktopEngineBuildState === "ready" ? theme.success : (backend.desktopEngineBuildState === "building" ? theme.accent : theme.warning)
                                    font.pixelSize: 12
                                    text: backend.desktopEngineBuildMessage || ""
                                }
                                Flow {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    ActionButton {
                                        objectName: "buildDesktopEngineBtn"
                                        text: backend.desktopEngineBuildState === "building" ? "Derleniyor…" : "Motoru derle / yenile"
                                        quiet: true
                                        enabled: backend.desktopEngineBuildState !== "building"
                                        onClicked: backend.startDesktopEngineBuild()
                                    }
                                    ActionButton {
                                        objectName: "installCargoBtn"
                                        visible: backend.desktopEngineBuildState === "cargo_missing"
                                        text: "cargo kur"
                                        onClicked: backend.suggestInstallCargo()
                                    }
                                    ActionButton {
                                        objectName: "stopDesktopEngineBtn"
                                        visible: Boolean(backend.desktopEngineBusy || backend.desktopEngineRunning)
                                        text: "Motoru durdur"
                                        quiet: true
                                        onClicked: backend.stopDesktopEngine()
                                    }
                                }

                                Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; Layout.topMargin: 2; Layout.bottomMargin: 2 }

                                Text { text: "Yetkili Muhafız sistem koruması (Arch/CachyOS paketi)"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                                Text {
                                    objectName: "helperLifecycleStatusText"
                                    Layout.fillWidth: true
                                    wrapMode: Text.WordWrap
                                    textFormat: Text.PlainText
                                    color: backend.helpersOutdated ? theme.warning : theme.success
                                    font.pixelSize: 12
                                    text: backend.helperStatusSummary
                                }
                                Flow {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    ActionButton {
                                        objectName: "updateHelpersButton"
                                        visible: backend.helpersOutdated
                                        text: "Muhafız korumasını güncelle (Tek sistem onayı)"
                                        enabled: backend.mode === "Root" && !backend.packages.busy
                                        onClicked: backend.updatePrivilegedHelpers()
                                    }
                                }

                                UiCheck { id: privacyDetails; objectName: "privacyDetailsCheck"; text: "Yerel tanılama araçları"; checked: false }
                                DiagnosticActions { visible: privacyDetails.checked }
                            }
                        }

                        StandingBansCard { visible: category.currentIndex === 5; Layout.fillWidth: true; bridge: backend.standingBans }

                        Loader {
                            active: category.currentIndex === 5
                            visible: active
                            Layout.fillWidth: true
                            sourceComponent: PrivacyRollbackPanel {
                                objectName: "settingsPrivacyRollbackPanel"
                                embedded: false
                                activeTab: 0
                            }
                        }

                        // External MCP server settings card hidden in UI; MCP infrastructure & permissions remain intact.
                        McpSettings { objectName: "mcpSettingsCard"; visible: false; Layout.fillWidth: true }
                    }

                    ComponentUpdates {
                        visible: category.currentIndex === 6 && !!backend.componentUpdates
                        Layout.fillWidth: true
                        service: backend.componentUpdates
                    }

                    // 7. Hakkında
                    AboutSettings {
                        visible: category.currentIndex === 7
                        Layout.fillWidth: true
                    }

                    // 8. Öğrenme ve Performans (bağımsız, tembel yüklenen sekme)
                    Loader {
                        id: learningPerformanceLoader
                        objectName: "learningPerformanceSettingsLoader"
                        active: category.currentIndex === 8
                        visible: active
                        Layout.fillWidth: true
                        sourceComponent: Component {
                            ColumnLayout {
                                id: learningPerfRoot
                                objectName: "learningPerformanceSettings"
                                width: parent ? parent.width : 0
                                spacing: 12

                                ActionButton {
                                    text: "Yaver ile incele"
                                    quiet: true
                                    enabled: !backend.busy
                                    onClicked: backend.inspectAppContext("learning", "performance")
                                }

                                readonly property var prefs: settings.learningPrefs || ({})
                                readonly property string stateKey: {
                                    if (settings.lrn && typeof settings.lrn.learningState === "string" && settings.lrn.learningState.length > 0)
                                        return settings.lrn.learningState
                                    if (Boolean(prefs.manualPaused) || (settings.lrn && Boolean(settings.lrn.learningManualPaused)))
                                        return "manually_paused"
                                    if (prefs.autoEnabled === false || (settings.lrn && settings.lrn.learningAutoEnabled === false))
                                        return "manually_off"
                                    return "active"
                                }
                                readonly property string stateLabel: {
                                    if (settings.lrn && typeof settings.lrn.learningStateLabelTr === "string" && settings.lrn.learningStateLabelTr.length > 0)
                                        return settings.lrn.learningStateLabelTr
                                    if (stateKey === "manually_off") return "Öğrenme kapalı"
                                    if (stateKey === "manually_paused") return "Geçici olarak duraklatıldı"
                                    if (stateKey === "auto_paused") return "Otomatik duraklatıldı"
                                    return "Öğrenme etkin"
                                }
                                readonly property string pauseReason: (settings.lrn && typeof settings.lrn.learningPauseReasonTr === "string")
                                    ? settings.lrn.learningPauseReasonTr
                                    : ""
                                readonly property bool autoEnabledVal: {
                                    if (typeof prefs.autoEnabled === "boolean") return prefs.autoEnabled
                                    if (settings.lrn && typeof settings.lrn.learningAutoEnabled === "boolean") return settings.lrn.learningAutoEnabled
                                    if (settings.lrn && settings.lrn.settings && typeof settings.lrn.settings.enabled === "boolean") return settings.lrn.settings.enabled
                                    return true
                                }
                                readonly property bool manualPausedVal: {
                                    if (typeof prefs.manualPaused === "boolean") return prefs.manualPaused
                                    if (settings.lrn && typeof settings.lrn.learningManualPaused === "boolean") return settings.lrn.learningManualPaused
                                    return stateKey === "manually_paused"
                                }
                                readonly property bool pauseInGamesVal: typeof prefs.pauseInGames === "boolean" ? prefs.pauseInGames : true
                                readonly property bool pauseOnHighRamVal: typeof prefs.pauseOnHighRam === "boolean" ? prefs.pauseOnHighRam : true
                                readonly property bool pauseOnHighCpuVal: typeof prefs.pauseOnHighCpu === "boolean" ? prefs.pauseOnHighCpu : true
                                readonly property bool autoMergeVal: typeof prefs.autoMergeDuplicates === "boolean" ? prefs.autoMergeDuplicates : true
                                readonly property bool autoEvalLowVal: typeof prefs.autoEvaluateLowSuccess === "boolean" ? prefs.autoEvaluateLowSuccess : true
                                readonly property bool autoCleanUnusedVal: typeof prefs.autoCleanUnused === "boolean" ? prefs.autoCleanUnused : true
                                readonly property bool autoPermDeleteVal: typeof prefs.autoPermanentDelete === "boolean" ? prefs.autoPermanentDelete : false
                                readonly property int archiveDaysVal: Math.max(7, Math.min(90, Number(prefs.archiveRetentionDays !== undefined ? prefs.archiveRetentionDays : 30)))
                                readonly property int unusedEvalDaysVal: Math.max(30, Math.min(365, Number(prefs.unusedEvalDays !== undefined ? prefs.unusedEvalDays : 90)))

                                // Bağımsızlık ve güvenlik sınırı bilgilendirmesi
                                SurfaceCard {
                                    objectName: "learningPerfPolicyCard"
                                    Layout.fillWidth: true
                                    implicitHeight: policyCol.implicitHeight + 24
                                    color: theme.surfaceAlt
                                    border.color: theme.accentBorder
                                    ColumnLayout {
                                        id: policyCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                                        spacing: 4
                                        Text {
                                            objectName: "learningPerfPolicyNote"
                                            Layout.fillWidth: true
                                            text: "Öğrenmeyi kapatmak mevcut becerilerin kullanımını ve gerçek zamanlı Muhafız güvenliğini etkilemez."
                                            color: theme.text
                                            font.pixelSize: 13
                                            font.weight: Font.DemiBold
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: "Mevcut durum: " + learningPerfRoot.stateLabel + (learningPerfRoot.pauseReason.length > 0 ? (" · Neden: " + learningPerfRoot.pauseReason) : "")
                                            color: learningPerfRoot.stateKey === "active" ? theme.success : (learningPerfRoot.stateKey === "manually_off" ? theme.muted : theme.warning)
                                            font.pixelSize: 12
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                        Text {
                                            objectName: "learningPerfResumeNote"
                                            Layout.fillWidth: true
                                            visible: learningPerfRoot.stateKey !== "active"
                                            text: learningPerfRoot.stateKey === "auto_paused"
                                                ? "Yeniden başlama koşulu: Kullanılabilir bellek %28'in üzerine çıktığında, işlemci kullanımı %70'in altına indiğinde ve oyun sona erdiğinde otomatik devam eder."
                                                : (learningPerfRoot.stateKey === "manually_paused"
                                                    ? "Yeniden başlama koşulu: Aşağıdaki «Manuel yeniden başlat» düğmesine bastığınızda devam eder."
                                                    : "Yeniden başlama koşulu: «Otomatik öğrenmeyi etkinleştir» anahtarını açtığınızda devam eder.")
                                            color: theme.muted
                                            font.pixelSize: 11
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                    }
                                }

                                // Kart 1: Otomatik Öğrenme ve Geçici Duraklatma
                                SurfaceCard {
                                    Layout.fillWidth: true
                                    implicitHeight: stateCardCol.implicitHeight + 34
                                    ColumnLayout {
                                        id: stateCardCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 17 }
                                        spacing: 12

                                        Text {
                                            text: "Otomatik Öğrenme Durumu"
                                            color: theme.text
                                            font.pixelSize: 15
                                            font.weight: Font.DemiBold
                                            textFormat: Text.PlainText
                                        }

                                        // 1. Otomatik öğrenme açık/kapalı
                                        UiSwitch {
                                            objectName: "perfAutoLearningSwitch"
                                            text: "Otomatik öğrenmeyi etkinleştir"
                                            checked: learningPerfRoot.autoEnabledVal
                                            onToggled: settings._setLearningAutoEnabled(checked)
                                        }

                                        Text {
                                            Layout.fillWidth: true
                                            text: "Doğrulanan görevlerden yeni yöntemler çıkarır ve bu cihazda yerel olarak saklar."
                                            color: theme.muted
                                            font.pixelSize: 12
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }

                                        // 2 & 3. Öğrenmeyi geçici duraklat / Manuel yeniden başlat
                                        Flow {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            ActionButton {
                                                objectName: "perfPauseLearningBtn"
                                                compact: true
                                                quiet: true
                                                enabled: learningPerfRoot.autoEnabledVal && !learningPerfRoot.manualPausedVal
                                                text: "Öğrenmeyi geçici duraklat"
                                                onClicked: settings._pauseLearningManually("Kullanıcı tarafından geçici olarak duraklatıldı")
                                            }
                                            ActionButton {
                                                objectName: "perfResumeLearningBtn"
                                                compact: true
                                                primary: learningPerfRoot.manualPausedVal || learningPerfRoot.stateKey === "auto_paused"
                                                enabled: learningPerfRoot.autoEnabledVal && (learningPerfRoot.manualPausedVal || learningPerfRoot.stateKey === "auto_paused")
                                                text: "Manuel yeniden başlat"
                                                onClicked: settings._resumeLearningManually()
                                            }
                                        }
                                    }
                                }

                                // Kart 2: Sistem Kaynağı ve Performans Koruması
                                SurfaceCard {
                                    Layout.fillWidth: true
                                    implicitHeight: perfGuardCol.implicitHeight + 34
                                    ColumnLayout {
                                        id: perfGuardCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 17 }
                                        spacing: 10

                                        Text {
                                            text: "Sistem Kaynağı ve Performans Koruması"
                                            color: theme.text
                                            font.pixelSize: 15
                                            font.weight: Font.DemiBold
                                            textFormat: Text.PlainText
                                        }

                                        // 4. Oyun sırasında duraklat
                                        UiSwitch {
                                            objectName: "perfPauseInGamesSwitch"
                                            text: "Oyun sırasında duraklat"
                                            checked: learningPerfRoot.pauseInGamesVal
                                            onToggled: settings._updateLearningPerfSetting("pauseInGames", checked)
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            Layout.leftMargin: 4
                                            text: "Oyun algılandığında duraklar; oyun ve kısa bekleme süresi bittiğinde otomatik devam eder."
                                            color: theme.muted
                                            font.pixelSize: 11
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }

                                        // 5. Yüksek RAM kullanımında duraklat (gerçek bellek baskısı ve eşikler)
                                        UiSwitch {
                                            objectName: "perfPauseHighRamSwitch"
                                            text: "Yüksek RAM kullanımında duraklat"
                                            checked: learningPerfRoot.pauseOnHighRamVal
                                            onToggled: settings._updateLearningPerfSetting("pauseOnHighRam", checked)
                                        }
                                        Text {
                                            objectName: "perfMemAvailableNote"
                                            Layout.fillWidth: true
                                            Layout.leftMargin: 4
                                            text: "Kullanılabilir bellek %20'nin altına indiğinde duraklar, %28'in üzerine çıktığında devam eder. Linux disk önbelleği bellek baskısı sayılmaz."
                                            color: theme.muted
                                            font.pixelSize: 11
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }

                                        // 6. Yüksek CPU kullanımında duraklat
                                        UiSwitch {
                                            objectName: "perfPauseHighCpuSwitch"
                                            text: "Yüksek CPU kullanımında duraklat"
                                            checked: learningPerfRoot.pauseOnHighCpuVal
                                            onToggled: settings._updateLearningPerfSetting("pauseOnHighCpu", checked)
                                        }
                                        Text {
                                            objectName: "perfCpuThresholdNote"
                                            Layout.fillWidth: true
                                            Layout.leftMargin: 4
                                            text: "İşlemci kullanımı %85'in üzerine çıktığında duraklar, %70'in altına indiğinde devam eder."
                                            color: theme.muted
                                            font.pixelSize: 11
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                    }
                                }

                                // Kart 3: Otomatik Temizlik, Saklama Süreleri ve Bakım
                                SurfaceCard {
                                    Layout.fillWidth: true
                                    implicitHeight: maintPerfCol.implicitHeight + 34
                                    ColumnLayout {
                                        id: maintPerfCol
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 17 }
                                        spacing: 10

                                        Text {
                                            text: "Otomatik Düzenleme, Temizlik ve Bakım"
                                            color: theme.text
                                            font.pixelSize: 15
                                            font.weight: Font.DemiBold
                                            textFormat: Text.PlainText
                                        }

                                        // 7. Gereksiz tekrarları otomatik birleştir
                                        UiSwitch {
                                            objectName: "perfAutoMergeDuplicatesSwitch"
                                            text: "Gereksiz tekrarları otomatik birleştir"
                                            checked: learningPerfRoot.autoMergeVal
                                            onToggled: settings._updateLearningPerfSetting("autoMergeDuplicates", checked)
                                        }

                                        // 8. Başarısız dersleri otomatik değerlendir
                                        UiSwitch {
                                            objectName: "perfAutoEvalLowSuccessSwitch"
                                            text: "Başarısız dersleri otomatik değerlendir"
                                            checked: learningPerfRoot.autoEvalLowVal
                                            onToggled: settings._updateLearningPerfSetting("autoEvaluateLowSuccess", checked)
                                        }

                                        // 9. Gereksiz kayıtları otomatik temizle
                                        UiSwitch {
                                            objectName: "perfAutoCleanUnusedSwitch"
                                            text: "Gereksiz kayıtları otomatik temizle (Arşiv'e taşır)"
                                            checked: learningPerfRoot.autoCleanUnusedVal
                                            onToggled: settings._updateLearningPerfSetting("autoCleanUnused", checked)
                                        }

                                        // 10. Otomatik kalıcı silme (varsayılan kapalı, zorunlu & sabitli uyarısı)
                                        UiSwitch {
                                            objectName: "perfAutoPermDeleteSwitch"
                                            text: "Otomatik kalıcı silme (varsayılan kapalı)"
                                            checked: learningPerfRoot.autoPermDeleteVal
                                            onToggled: settings._updateLearningPerfSetting("autoPermanentDelete", checked)
                                        }
                                        Text {
                                            objectName: "perfAutoPermDeleteWarning"
                                            Layout.fillWidth: true
                                            Layout.leftMargin: 4
                                            text: "Varsayılan olarak kapalıdır. Etkinleştirilse bile zorunlu temel kayıtları ve sabitli/korunan kayıtları asla etkilemez; silmeden önce yerel yedek saklar."
                                            color: learningPerfRoot.autoPermDeleteVal ? theme.warning : theme.muted
                                            font.pixelSize: 11
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }

                                        Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; Layout.topMargin: 2; Layout.bottomMargin: 2 }

                                        // 11. Arşiv saklama süresi (gün: 7–90, varsayılan 30)
                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            spacing: 4
                                            RowLayout {
                                                Layout.fillWidth: true
                                                Text {
                                                    Layout.fillWidth: true
                                                    text: "Arşiv saklama süresi (7–90 gün)"
                                                    color: theme.text
                                                    font.pixelSize: 13
                                                    font.weight: Font.Medium
                                                    wrapMode: Text.WordWrap
                                                    textFormat: Text.PlainText
                                                }
                                                Text {
                                                    objectName: "perfArchiveRetentionValueText"
                                                    text: String(Math.round(archiveRetentionSlider.value)) + " gün"
                                                    color: theme.accent
                                                    font.pixelSize: 13
                                                    font.weight: Font.DemiBold
                                                    textFormat: Text.PlainText
                                                }
                                            }
                                            UiSlider {
                                                id: archiveRetentionSlider
                                                objectName: "perfArchiveRetentionSlider"
                                                Layout.fillWidth: true
                                                from: 7
                                                to: 90
                                                stepSize: 1
                                                value: learningPerfRoot.archiveDaysVal
                                                onMoved: settings._updateLearningPerfSetting("archiveRetentionDays", Math.round(value))
                                            }
                                        }

                                        // 12. Kullanılmayan kayıtları değerlendirme süresi (gün: 30–365, varsayılan 90)
                                        ColumnLayout {
                                            Layout.fillWidth: true
                                            spacing: 4
                                            RowLayout {
                                                Layout.fillWidth: true
                                                Text {
                                                    Layout.fillWidth: true
                                                    text: "Kullanılmayan kayıtları değerlendirme süresi (30–365 gün)"
                                                    color: theme.text
                                                    font.pixelSize: 13
                                                    font.weight: Font.Medium
                                                    wrapMode: Text.WordWrap
                                                    textFormat: Text.PlainText
                                                }
                                                Text {
                                                    objectName: "perfUnusedEvalDaysValueText"
                                                    text: String(Math.round(unusedEvalDaysSlider.value)) + " gün"
                                                    color: theme.accent
                                                    font.pixelSize: 13
                                                    font.weight: Font.DemiBold
                                                    textFormat: Text.PlainText
                                                }
                                            }
                                            UiSlider {
                                                id: unusedEvalDaysSlider
                                                objectName: "perfUnusedEvalDaysSlider"
                                                Layout.fillWidth: true
                                                from: 30
                                                to: 365
                                                stepSize: 5
                                                value: learningPerfRoot.unusedEvalDaysVal
                                                onMoved: settings._updateLearningPerfSetting("unusedEvalDays", Math.round(value))
                                            }
                                        }

                                        Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; Layout.topMargin: 2; Layout.bottomMargin: 2 }

                                        // 13 & 14. Bakımı şimdi çalıştır / Son bakımı geri al
                                        Flow {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            ActionButton {
                                                objectName: "perfRunMaintenanceNowBtn"
                                                compact: true
                                                primary: true
                                                glyph: "refresh"
                                                text: "Bakımı şimdi çalıştır"
                                                onClicked: settings._runLearningMaintenanceNow()
                                            }
                                            ActionButton {
                                                objectName: "perfUndoLastMaintenanceBtn"
                                                compact: true
                                                quiet: true
                                                text: "Son bakımı geri al"
                                                onClicked: settings._undoLastLearningMaintenance()
                                            }
                                        }

                                        StatusBadge {
                                            visible: Boolean(settings.lrn && settings.lrn.statusMessage && settings.lrn.statusMessage.length > 0)
                                            text: settings.lrn ? String(settings.lrn.statusMessage || "") : ""
                                            tone: settings.lrn ? String(settings.lrn.statusTone || "success") : "success"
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
}

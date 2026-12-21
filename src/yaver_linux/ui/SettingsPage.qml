import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: settings
    objectName: "settingsPage"
    property alias currentCategory: category.currentIndex
    Theme { id: theme }

    readonly property bool sideNavigation: width >= 820
    readonly property var activeMeta: category.categories[Math.max(0, Math.min(category.currentIndex, category.categories.length - 1))]

    radius: theme.radiusCard
    color: theme.background
    border.color: theme.border
    clip: true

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
            readonly property var categories: [
                {title: "Genel", subtitle: "Kişisel tercihler, hafıza ve arka plan araştırması", glyph: "settings"},
                {title: "Hesaplar ve Abonelikler", subtitle: "ChatGPT aboneliği, OpenAI API bağlantısı ve model seçimi", glyph: "key"},
                {title: "Sesli Asistan", subtitle: "Ses motorları, mikrofon algılama ve konuşma tercihleri", glyph: "mic"},
                {title: "Görünüm", subtitle: "Tema seçimi, animasyon kalitesi ve küre tercihleri", glyph: "layers"},
                {title: "İnternet", subtitle: "Arama sağlayıcı önceliği, kotalar ve bağlantı ayarları", glyph: "globe"},
                {title: "Gizlilik ve Güvenlik", subtitle: "İzinler, veri saklama tercihleri, çalışma modu koruması ve yerel tanılama", glyph: "shield"},
                {title: "Bileşen Güncellemeleri", subtitle: "Kurulu sürümler, karşılaştırma ve geri dönüş", glyph: "layers"},
                {title: "Hakkında", subtitle: "Sürüm bilgisi, uygulama güncellemeleri, lisans ve geri bildirim", glyph: "info"}
            ]
            property int currentIndex: 0
            readonly property int count: categories.length
            onCurrentIndexChanged: {
                settings.resetScroll()
                if (currentIndex === 6 && backend.componentUpdates)
                    backend.componentUpdates.populate()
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

                Text {
                    visible: settings.sideNavigation
                    Layout.leftMargin: 12
                    text: "KATEGORİLER"
                    color: theme.subtle
                    font.pixelSize: 10
                    font.letterSpacing: 1.6
                    font.weight: Font.DemiBold
                }

                GridLayout {
                    id: categoryGrid
                    Layout.fillWidth: true
                    columns: settings.sideNavigation ? 1 : (settings.width >= 640 ? 3 : 2)
                    columnSpacing: 6
                    rowSpacing: settings.sideNavigation ? 8 : 6
                    Repeater {
                        model: category.categories
                        delegate: NavItem {
                            required property int index
                            required property var modelData
                            objectName: "settingsCategory" + index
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
                            onClicked: category.currentIndex = index
                        }
                    }
                }

                Item {
                    visible: settings.sideNavigation
                    Layout.fillHeight: true
                }

                Rectangle {
                    visible: settings.sideNavigation
                    Layout.fillWidth: true
                    height: 1
                    color: theme.borderSubtle
                }

                Text {
                    visible: settings.sideNavigation
                    Layout.fillWidth: true
                    Layout.leftMargin: 6
                    Layout.rightMargin: 6
                    text: category.count + " kategori · Değişiklikler anında uygulanır"
                    color: theme.subtle
                    font.pixelSize: 11
                    wrapMode: Text.WordWrap
                }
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
                            id: startupBriefingCard
                            objectName: "generalStartupBriefingCard"
                            toggleObjectName: "toggleGeneralStartupBriefing"
                            Layout.fillWidth: true
                            title: "Akıllı Başlangıç Özeti"
                            subtitle: backend.startupBriefingEnabled ? "Etkin · " + (backend.startupBriefingFrequency === "morning_and_evening" ? "Sabah ve akşam" : (backend.startupBriefingFrequency === "every_start" ? "Her açılışta" : "Günde bir kez")) : "Kapalı (isteğe bağlı)"
                            glyph: "bell"
                            expanded: false

                            UiSwitch {
                                objectName: "startupBriefingEnabled"
                                text: "Açılışta akıllı Türkçe durum özeti sun"
                                checked: backend.startupBriefingEnabled
                                onToggled: backend.setStartupBriefingEnabled(checked)
                            }
                            Text { text: "Selamlama adı (isteğe bağlı)"; color: theme.textSecondary; font.pixelSize: 12 }
                            RowLayout {
                                Layout.fillWidth: true; spacing: 8
                                SettingInput {
                                    id: briefingName
                                    objectName: "startupBriefingName"
                                    text: backend.addressName
                                    placeholderText: "Örn. Deniz"
                                    maximumLength: 60
                                    Layout.fillWidth: true
                                }
                                ActionButton { text: "Kaydet"; onClicked: backend.setAddressName(briefingName.text) }
                            }
                            Text { text: "Selamlama sıklığı"; color: theme.textSecondary; font.pixelSize: 12 }
                            UiCombo { label: "Selamlama sıklığı"
                                objectName: "startupBriefingFrequency"
                                Layout.fillWidth: true
                                model: ["Günde bir kez", "Sabah ve akşam", "Her açılışta"]
                                currentIndex: backend.startupBriefingFrequency === "morning_and_evening" ? 1 : (backend.startupBriefingFrequency === "every_start" ? 2 : 0)
                                onActivated: backend.setStartupBriefingFrequency(currentIndex === 1 ? "morning_and_evening" : (currentIndex === 2 ? "every_start" : "once_daily"))
                            }
                            UiSwitch { objectName: "startupBriefingWeather"; text: "Yerel hava durumu ve önemli hava uyarıları"; checked: backend.startupBriefingWeather; onToggled: backend.setStartupBriefingOption("weather", checked) }
                            UiSwitch { objectName: "startupBriefingNews"; text: "Yalnızca gerçekten önemli gündem başlıkları"; checked: backend.startupBriefingNews; onToggled: backend.setStartupBriefingOption("news", checked) }
                            UiSwitch { objectName: "startupBriefingSecurity"; text: "Kritik güvenlik duyuruları ve paket uyumluluk kontrolü"; checked: backend.startupBriefingSecurity; onToggled: backend.setStartupBriefingOption("security", checked) }
                            UiSwitch { objectName: "startupBriefingSystemHealth"; text: "Açılış süresi, donanım sağlığı ve servis kontrolleri"; checked: backend.startupBriefingSystemHealth; onToggled: backend.setStartupBriefingOption("system_health", checked) }
                            UiSwitch { objectName: "startupBriefingUpdates"; text: "Bekleyen güvenlik güncellemeleri (salt okunur)"; checked: backend.startupBriefingUpdates; onToggled: backend.setStartupBriefingOption("updates", checked) }
                            UiSwitch { objectName: "startupBriefingTasks"; text: "Yaklaşan zamanlanmış görevler"; checked: backend.startupBriefingTasks; onToggled: backend.setStartupBriefingOption("tasks", checked) }
                            UiSwitch { objectName: "startupBriefingSpoken"; text: "Yapılandırılmış Yaver sesiyle sesli özet oku"; checked: backend.startupBriefingSpoken; onToggled: backend.setStartupBriefingOption("spoken", checked) }
                            RowLayout {
                                Layout.fillWidth: true; spacing: 8
                                ActionButton {
                                    objectName: "previewStartupBriefing"
                                    text: backend.startupBriefingBusy ? "Hazırlanıyor..." : "Şimdi Önizle"
                                    enabled: !backend.startupBriefingBusy
                                    onClicked: backend.previewStartupBriefing()
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: "Sıfır gereksiz yapay zekâ çağrısı · otomatik sistem değişikliği yapılmaz"
                                    color: theme.muted
                                    font.pixelSize: 11
                                    wrapMode: Text.WordWrap
                                }
                            }
                            Rectangle {
                                visible: backend.startupBriefingLastText.length > 0
                                Layout.fillWidth: true
                                implicitHeight: briefingPreviewText.implicitHeight + 16
                                radius: 8
                                color: theme.surfaceAlt
                                border.color: theme.borderSubtle
                                Text {
                                    id: briefingPreviewText
                                    objectName: "startupBriefingPreviewText"
                                    anchors.fill: parent
                                    anchors.margins: 8
                                    text: backend.startupBriefingLastText
                                    textFormat: Text.PlainText
                                    color: theme.text
                                    font.pixelSize: 12
                                    wrapMode: Text.WordWrap
                                }
                            }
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
                            id: knowledgeHubCard
                            objectName: "generalKnowledgeHubCard"
                            toggleObjectName: "toggleGeneralKnowledgeHub"
                            Layout.fillWidth: true
                            title: "Kişisel Bilgi Merkezi ve Birleşik Arama"
                            subtitle: (backend.knowledgeHub && backend.knowledgeHub.stats ? (backend.knowledgeHub.stats.documentCount + " belge · " + backend.knowledgeHub.stats.rootCount + " klasör (tamamen yerel)") : "Yerel FTS5 klasör indeksi ve hızlı arama")
                            glyph: "search"
                            expanded: false

                            Loader {
                                active: knowledgeHubCard.expanded
                                visible: active
                                Layout.fillWidth: true
                                sourceComponent: KnowledgeHubPanel {
                                    embedded: true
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
                            Text {
                                visible: backend.chatProvider === "antigravity_acp" && !backend.acpAvailable
                                Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                text: "Yerel `agy` CLI bulunamadı. Google AI Pro (Antigravity ACP) için resmî `agy` CLI kurulu olmalıdır."
                                color: theme.warning; font.pixelSize: 12; lineHeight: 1.35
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
                                            text: "Öncelik sırası (1–3 arası doğrudan seçin; çakışan öncelikler otomatik yer değiştirir. Kotası müsait ilk sağlayıcı seçilir; değişiklik yapan işlemler tekrarlanmaz):"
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
                                    text: "Sağlayıcılar birbirinden tamamen ayrıdır; sessiz sağlayıcı geçişi, otomatik hesap döndürme veya ücretli API'ye otomatik geçiş yapılmaz. Doğrulama kodları kaydedilmez ve günlüğe yazılmaz."
                                    color: theme.muted; font.pixelSize: 11; lineHeight: 1.35
                                }
                                Text {
                                    objectName: "accountLimitationText"
                                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    visible: backend.accountLimitation.length > 0
                                    text: backend.accountLimitation
                                    color: theme.subtle; font.pixelSize: 11; lineHeight: 1.3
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
                                Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 11; text: backend.integrations.status + "\nÜcretli API sessizce açılmaz. Otomatik modda bile her kayıt için ayrı onay gerekir. Teknik adlar bağlamsal ipucudur; transkriptte kör kelime değiştirme yapılmaz." }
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

                    // 7. Hakkında (menünün en altı)
                    AboutSettings {
                        visible: category.currentIndex === 7
                        Layout.fillWidth: true
                    }
                }
            }
        }
    }
}

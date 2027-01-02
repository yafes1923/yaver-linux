import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SurfaceCard {
    id: root
    Theme { id: theme }
    implicitHeight: tools.implicitHeight + 28

    readonly property var providerIds: ["auto", "serper", "brave", "exa", "searxng", "tavily"]
    readonly property var braveQuota: backend.network.budget.status
    readonly property var serperQuota: backend.network.serperBudget.status
    readonly property var rankIds: ["exa", "serper", "tavily", "brave"]
    readonly property var rankLabels: ["Exa", "Google (Serper)", "Tavily", "Brave"]
    readonly property var tavilyUsage: backend.network.tavilyUsage
    readonly property var tavilyServer: backend.network.tavilyServerUsage
    readonly property var disabled: backend.network.disabledSearchProviders
    readonly property var exaUsage: backend.network.exaUsage

    ColumnLayout {
        id: tools
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: 14
        spacing: 9

        Text { text: "Arama sağlayıcıları ve öncelik sırası"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
        Text {
            objectName: "networkStatusSummary"
            Layout.fillWidth: true
            text: backend.network.lastResearchRoute || backend.network.status
            color: theme.muted; wrapMode: Text.WordWrap; textFormat: Text.PlainText
        }
        UiBusy {
            objectName: "networkProgress"
            running: backend.network.busy; visible: running
            Layout.preferredWidth: 22; Layout.preferredHeight: 22
        }

        UiCombo {
            objectName: "searchRoutingModeSelector"
            Layout.fillWidth: true
            model: ["Otomatik", "Manuel"]
            currentIndex: backend.network.searchRoutingMode === "auto" ? 0 : 1
            enabled: !backend.network.busy && !backend.busy
            Accessible.name: "Arama yöntemi"
            onActivated: backend.network.setSearchRoutingMode(currentIndex === 0 ? "auto" : "manual")
        }

        UiCombo {
            objectName: "searchProviderSelector"
            visible: backend.network.searchRoutingMode === "manual" && !backend.network.savedSearchOrder
            enabled: !backend.network.busy && !backend.busy
            Layout.fillWidth: true
            model: ["Otomatik", "Google (Serper)", "Brave Search", "Exa", "SearXNG", "Tavily"]
            currentIndex: Math.max(0, providerIds.indexOf(backend.network.searchProvider))
            Accessible.name: "Mevcut sağlayıcı"
            onActivated: backend.network.setSearchProvider(providerIds[currentIndex])
        }

        GridLayout {
            Layout.fillWidth: true
            columns: 3
            columnSpacing: 8
            rowSpacing: 5
            readonly property bool automatic: backend.network.searchRoutingMode === "auto"
            Repeater {
                model: ["Ana", "1. yedek", "2. yedek", "3. yedek"]
                delegate: Text {
                    required property int index
                    required property string modelData
                    Layout.row: index
                    Layout.column: 0
                    text: modelData
                    color: theme.textSecondary
                }
            }
            Repeater {
                model: 4
                delegate: Item {
                    required property int index
                    readonly property string provider: backend.network.searchOrder[index]
                    Layout.row: index
                    Layout.column: 1
                    Layout.fillWidth: true
                    Layout.minimumWidth: rankText.implicitWidth + 8
                    implicitHeight: rankBox.visible ? rankBox.implicitHeight : rankText.implicitHeight + 8
                    UiCombo {
                        id: rankBox
                        objectName: "searchRank" + parent.index
                        anchors.fill: parent
                        visible: backend.network.searchRoutingMode === "manual"
                        model: rankLabels
                        currentIndex: rankIds.indexOf(parent.provider)
                        enabled: !backend.busy && !backend.network.busy
                        Accessible.name: "Arama önceliği " + (parent.index + 1)
                        onActivated: backend.network.setSearchRank(parent.index, rankIds[currentIndex])
                    }
                    Text {
                        id: rankText
                        anchors.verticalCenter: parent.verticalCenter
                        width: parent.width
                        elide: Text.ElideRight
                        visible: !rankBox.visible
                        text: rankLabels[rankIds.indexOf(parent.provider)] || ""
                        color: theme.text
                    }
                }
            }
            Repeater {
                model: 4
                delegate: UiCheck {
                    required property int index
                    readonly property string provider: backend.network.searchOrder[index]
                    Layout.row: index
                    Layout.column: 2
                    Layout.fillWidth: false
                    objectName: "searchEnabled-" + provider
                    text: "Etkin"
                    checked: disabled.indexOf(provider) < 0
                    enabled: !backend.busy && !backend.network.busy
                    Accessible.name: (rankLabels[rankIds.indexOf(provider)] || "") + " etkin"
                    onToggled: backend.network.setSearchEnabled(provider, checked)
                }
            }
        }
        UiCheck {
            id: advanced
            objectName: "networkAdvanced"
            text: "Gelişmiş ayarlar"
            checked: false
        }
        NetworkProviderCard {
            Layout.fillWidth: true
            visible: advanced.checked
            title: "Google (Serper)"
            cardId: "networkCard-serper"
            ColumnLayout {
                id: serperCol
                Layout.fillWidth: true
                spacing: 8
                RowLayout {
                    Layout.fillWidth: true
                    Text { text: "Google (Serper)"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                    Item { Layout.fillWidth: true }
                    Text {
                        objectName: "serperConfiguredBadge"
                        text: backend.integrations.serperConfigured ? "Anahtar kayıtlı" : "Anahtar eklenmedi"
                        color: backend.integrations.serperConfigured ? theme.success : theme.muted
                        font.pixelSize: 12
                    }
                }
                SettingInput {
                    id: serperKey
                    objectName: "serperApiKeyInput"
                    Layout.fillWidth: true
                    echoMode: TextInput.Password
                    maximumLength: 512
                    placeholderText: "Serper API anahtarı · Güvenli kimlik deposu (maskeli)"
                    selectByMouse: true
                }
                Flow {
                    Layout.fillWidth: true; spacing: 8
                    ActionButton {
                        objectName: "saveSerperKeyButton"
                        text: "Serper anahtarını güvenli kaydet"
                        enabled: !backend.integrations.busy && serperKey.text.length > 0
                        onClicked: { backend.integrations.saveKey("serper-search", serperKey.text); serperKey.clear() }
                    }
                    ActionButton {
                        objectName: "clearSerperKeyButton"
                        text: "Serper anahtarını kaldır"
                        enabled: backend.integrations.serperConfigured && !backend.integrations.busy
                        onClicked: backend.integrations.clearKey("serper-search")
                    }
                    ActionButton {
                        text: "Serper deposunu kontrol et (ağ kullanmaz)"
                        enabled: !backend.integrations.busy
                        onClicked: backend.integrations.checkKey("serper-search")
                    }
                    ActionButton {
                        objectName: "testSerperConnection"
                        text: "Serper bağlantısını test et (1 kredi)"
                        enabled: backend.integrations.serperConfigured && disabled.indexOf("serper") < 0 && !backend.network.busy && !backend.busy
                        onClicked: backend.network.checkSerper()
                    }
                }
                Text {
                    objectName: "serperQuotaSummary"
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: serperQuota.state === "exhausted" ? theme.danger : theme.textSecondary
                    textFormat: Text.PlainText
                    text: {
                        var used = serperQuota.used || 0
                        var rem = serperQuota.remaining !== undefined ? serperQuota.remaining : 2500
                        var tot = serperQuota.total || 2500
                        var unc = serperQuota.uncertain || 0
                        var line = "Kredi (yerel sayaç): Kullanılan " + used + " · Kalan " + rem + " / " + tot + " (aylık yenilenmez)"
                        if (unc > 0) line += " · Belirsiz deneme: " + unc
                        if (serperQuota.lastUsed) line += "\nSon kullanım: " + backend.formatDateTime(serperQuota.lastUsed)
                        if (serperQuota.lastError) line += "\nSon hata: " + serperQuota.lastError
                        line += "\nBakiye notu: " + (serperQuota.balanceSource || "Yerel sayaç; sunucu bakiyesi API üzerinden doğrulanamadı.")
                        return line
                    }
                }
                Text {
                    Layout.fillWidth: true
                    text: "Uyarı: Serper bağlantı testi google.serper.dev uç noktasına 1 gerçek arama isteği gönderir ve 1 kredi tüketebilir. 2.500 ücretsiz başlangıç kredisi aylık yenilenmez."
                    color: theme.muted
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    textFormat: Text.PlainText
                }
            }
        }

        NetworkProviderCard {
            Layout.fillWidth: true
            visible: advanced.checked
            title: "Exa"
            cardId: "networkCard-exa"
            ColumnLayout {
                id: exaColumn
                Layout.fillWidth: true
                spacing: 8
                Text {
                    text: backend.integrations.exaConfigured ? "Exa · Anahtar kayıtlı" : "Exa · Anahtar eklenmedi"
                    color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold
                }
                SettingInput {
                    id: exaKey
                    objectName: "exaApiKeyInput"
                    Layout.fillWidth: true
                    echoMode: TextInput.Password
                    inputMethodHints: Qt.ImhHiddenText | Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
                    placeholderText: "Exa API anahtarı"
                    Accessible.name: "Exa API anahtarı"
                }
                GridLayout {
                    Layout.fillWidth: true
                    columns: width >= 460 ? 2 : 1
                    ActionButton {
                        objectName: "saveExaKeyButton"
                        text: "Anahtarı güvenli kaydet"
                        enabled: !backend.integrations.busy && exaKey.text.length > 0
                        onClicked: { backend.integrations.saveKey("exa-search", exaKey.text); exaKey.clear() }
                    }
                    ActionButton {
                        text: "Exa anahtarını kaldır"
                        enabled: backend.integrations.exaConfigured && !backend.integrations.busy
                        onClicked: backend.integrations.clearKey("exa-search")
                    }
                }
                UiCombo {
                    objectName: "exaModeSelector"
                    Layout.fillWidth: true
                    model: ["Lite · 0,004 ABD doları / istek", "Auto · 0,007 ABD doları / istek"]
                    currentIndex: backend.network.exaMode === "auto" ? 1 : 0
                    onActivated: backend.network.setExaMode(currentIndex === 1 ? "auto" : "lite")
                    Accessible.name: "Exa arama modu"
                }
                ActionButton {
                    objectName: "testExaConnection"
                    text: "Exa bağlantısını test et (1 istek)"
                    enabled: backend.integrations.exaConfigured && disabled.indexOf("exa") < 0 && !backend.network.busy && !backend.busy
                    onClicked: backend.network.checkExa()
                }
                Text {
                    visible: text.length > 0
                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    text: backend.network.exaCheckStatus
                    color: backend.network.errorCategory ? theme.danger : theme.textSecondary
                }
                Text {
                    objectName: "exaQuotaSummary"
                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    color: exaUsage.nearLimit ? theme.danger : theme.textSecondary
                    text: (exaUsage.known
                          ? "Aylık kota dönemi · " + exaUsage.requests + " istek · Tahmini " + Number(exaUsage.estimatedDollars).toLocaleString(Qt.locale("tr_TR"), 'f', 3) + " / 10 ABD doları"
                          : "Exa yerel kullanım kaydı okunamadı.")
                          + (exaUsage.nearLimit ? "\nYerel aylık kullanım sınırına yaklaşıldı." : "")
                          + "\nGerçek hesap bakiyesi Exa panelinden görülebilir. Tahmin diğer uygulamaların kullanımını içermez."
                }
            }
        }

        NetworkProviderCard {
            Layout.fillWidth: true
            visible: advanced.checked
            title: "Tavily"
            cardId: "networkCard-tavily"
            ColumnLayout {
                id: tavilyColumn
                Layout.fillWidth: true
                spacing: 8
                Text {
                    text: backend.integrations.tavilyConfigured ? "Tavily · Anahtar kayıtlı" : "Tavily · Anahtar eklenmedi"
                    color: theme.text; font.weight: Font.DemiBold
                }
                SettingInput {
                    id: tavilyKey; objectName: "tavilyApiKeyInput"; Layout.fillWidth: true
                    maximumLength: 512; echoMode: TextInput.Password
                    inputMethodHints: Qt.ImhHiddenText | Qt.ImhSensitiveData | Qt.ImhNoPredictiveText
                    placeholderText: "Tavily API anahtarı"
                    Accessible.name: "Tavily API anahtarı"
                }
                ActionButton {
                    objectName: "saveTavilyKeyButton"
                    text: "Tavily anahtarını güvenli kaydet"
                    enabled: !backend.integrations.busy && tavilyKey.text.length > 0
                    onClicked: { backend.integrations.saveKey("tavily-search", tavilyKey.text); tavilyKey.clear() }
                }
                ActionButton {
                    text: "Tavily anahtarını kaldır"
                    enabled: backend.integrations.tavilyConfigured && !backend.integrations.busy
                    onClicked: backend.integrations.clearKey("tavily-search")
                }
                UiCombo {
                    objectName: "tavilyModeSelector"; Layout.fillWidth: true
                    model: ["Basic · 1 kredi", "Advanced · 2 kredi"]
                    currentIndex: backend.network.tavilyMode === "advanced" ? 1 : 0
                    enabled: !backend.busy && !backend.network.busy
                    onActivated: backend.network.setTavilyMode(currentIndex === 1 ? "advanced" : "basic")
                    Accessible.name: "Tavily arama derinliği"
                }
                ActionButton {
                    objectName: "testTavilyConnection"
                    text: "Tavily bağlantısını test et"
                    enabled: backend.integrations.tavilyConfigured && disabled.indexOf("tavily") < 0 && !backend.network.busy && !backend.busy
                    onClicked: backend.network.checkProvider("tavily")
                }
                ActionButton {
                    text: "Tavily sunucu bakiyesini getir"
                    enabled: backend.integrations.tavilyConfigured && disabled.indexOf("tavily") < 0 && !backend.network.busy && !backend.busy
                    onClicked: backend.network.checkTavilyUsage()
                }
                Text {
                    objectName: "tavilyQuotaSummary"; Layout.fillWidth: true; wrapMode: Text.WordWrap
                    color: tavilyUsage.nearLimit ? theme.danger : theme.textSecondary
                    text: (tavilyUsage.known ? "Aylık kota dönemi · Yerel tahmin " + tavilyUsage.used + "/1000 kredi"
                                             : "Yerel Tavily kullanım kaydı okunamadı.")
                          + (tavilyUsage.nearLimit ? " · Aylık sınıra yaklaşıldı." : "")
                          + (tavilyServer.observed && backend.integrations.tavilyConfigured
                             ? "\nSunucu plan bakiyesi (" + tavilyServer.observed + ") · " + tavilyServer.remaining + "/" + tavilyServer.limit
                             : "\nSunucu bakiyesi henüz doğrulanmadı.")
                }
            }
        }

        NetworkProviderCard {
            Layout.fillWidth: true
            visible: advanced.checked
            title: "Brave Search"
            cardId: "networkCard-brave"
            ColumnLayout {
                id: braveCol
                Layout.fillWidth: true
                spacing: 8
                RowLayout {
                    Layout.fillWidth: true
                    Text { text: "Brave Search"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                    Item { Layout.fillWidth: true }
                    Text {
                        text: backend.integrations.braveConfigured ? "Anahtar kayıtlı" : "Anahtar eklenmedi"
                        color: backend.integrations.braveConfigured ? theme.success : theme.muted
                        font.pixelSize: 12
                    }
                }
                SettingInput {
                    id: braveKey
                    objectName: "braveApiKeyInput"
                    Layout.fillWidth: true
                    echoMode: TextInput.Password
                    maximumLength: 512
                    placeholderText: "Brave Search API anahtarı · Güvenli kimlik deposu"
                    selectByMouse: true
                }
                Flow {
                    Layout.fillWidth: true; spacing: 8
                    ActionButton {
                        text: "Brave anahtarını güvenli kaydet"
                        enabled: !backend.integrations.busy && braveKey.text.length > 0
                        onClicked: { backend.integrations.saveKey("brave-search", braveKey.text); braveKey.clear() }
                    }
                    ActionButton {
                        text: "Brave anahtarını kaldır"
                        enabled: backend.integrations.braveConfigured && !backend.integrations.busy
                        onClicked: backend.integrations.clearKey("brave-search")
                    }
                    ActionButton {
                        text: "Brave deposunu kontrol et (ağ kullanmaz)"
                        enabled: !backend.integrations.busy
                        onClicked: backend.integrations.checkKey("brave-search")
                    }
                }
                ActionButton {
                    objectName: "testBraveConnection"
                    text: "Brave bağlantısını test et (1 istek)"
                    enabled: backend.integrations.braveConfigured && disabled.indexOf("brave") < 0 && !backend.network.busy && !backend.busy
                    onClicked: backend.network.checkBrave()
                }
                Text {
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    font.pixelSize: 12
                    color: braveQuota.state === "daily_limit" || braveQuota.state === "monthly_limit" ? theme.danger : theme.textSecondary
                    textFormat: Text.PlainText
                    text: braveQuota.known
                          ? "Brave kotası: Günlük " + braveQuota.daily + " · Aylık " + braveQuota.monthly + " · Yenilenme: " + braveQuota.renewal
                          : "Brave kotası: Henüz kullanım kaydı yok (sınır: günde 50, ayda 500)."
                }
            }
        }

        NetworkProviderCard {
            Layout.fillWidth: true
            visible: advanced.checked
            title: "Bağlantı durumu ve diğer araçlar"
            cardId: "networkCard-tools"

            Text { Layout.fillWidth: true; text: backend.network.status; color: theme.muted; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
            Text { Layout.fillWidth: true; text: backend.integrations.status; color: theme.muted; wrapMode: Text.WordWrap; textFormat: Text.PlainText }

            ActionButton {
                objectName: "verifyAllSearchKeysButton"
                text: "Tüm arama anahtarlarını güvenli depoda doğrula (ağ kullanmaz)"
                enabled: !backend.integrations.busy && !backend.busy
                onClicked: backend.integrations.checkAllSearchKeys()
            }

            ActionButton {
                objectName: "testSearchConnection"
                text: "Seçili sağlayıcı bağlantısını test et (1 arama)"
                enabled: !backend.network.busy && !backend.busy
                onClicked: backend.network.checkSearch()
            }

            ActionButton {
                objectName: "recommendedSearchOrder"
                text: "Önerilen sırayı manuel olarak kaydet"
                enabled: !backend.busy && !backend.network.busy
                onClicked: backend.network.applyRecommendedSearchOrder()
            }
            ActionButton {
                text: "SearXNG kullan"
                enabled: !backend.busy && !backend.network.busy
                onClicked: backend.network.setSearchProvider("searxng")
            }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12; text: "Anahtar yoksa Vikipedi, haber akışları ve açık resmî kaynaklar kullanılır; bütün web taranmaz." }
            SettingInput { id: searchEndpoint; Layout.fillWidth: true; text: backend.network.searchEndpoint; placeholderText: "Opsiyonel SearXNG sunucusu: https://izinli-arama-sunucusu.example/search"; selectByMouse: true }
            ActionButton { text: "SearXNG adresini kaydet"; enabled: !backend.network.busy; onClicked: backend.network.setSearchEndpoint(searchEndpoint.text) }

            RowLayout {
                SettingInput { id: imageQuery; Layout.fillWidth: true; placeholderText: "Görsel araması: konu (Brave)" }
                ActionButton { text: "Görsel ara"; enabled: imageQuery.text.trim().length > 1 && !backend.network.busy && !backend.busy; onClicked: backend.network.searchImages(imageQuery.text) }
            }
            Text {
                Layout.fillWidth: true
                text: "Sohbette /ara konu; güncel haber, yazılım sürümü veya Linux hata araştırmaları seçili sağlayıcıyı kullanır. Kaynak tarihleri doğrulanamazsa canlı veri iddiası yapılmaz."
                color: theme.muted
                wrapMode: Text.WordWrap
                font.pixelSize: 12
                textFormat: Text.PlainText
            }
        }
    }
}

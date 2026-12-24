import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

// Settings > Hesaplar ve Abonelikler, shown by SettingsPage.
SurfaceCard {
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
                font.pixelSize: 12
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
                            font.pixelSize: 15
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
                                    font.pixelSize: 12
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
                            font.pixelSize: 12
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
                                font.pixelSize: 12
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
                                color: theme.textSecondary; font.pixelSize: 12
                            }
                            Text {
                                objectName: "freeProviderTasksText"
                                Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                text: "Uygun görevler: " + (backend.freeProviderSummary.suitable_tasks || "") + " " + (backend.freeProviderSummary.restricted_tasks || "")
                                color: theme.textSecondary; font.pixelSize: 12
                            }
                            Text {
                                Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                text: (backend.freeProviderSummary.privacy || "") + " Anahtar: openrouter.ai/keys"
                                color: theme.muted; font.pixelSize: 12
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
                    font.pixelSize: 12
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
                        font.pixelSize: 12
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
            Text { Layout.fillWidth: true; text: "Durum: " + backend.status; wrapMode: Text.WordWrap; textFormat: Text.PlainText; color: theme.textSecondary; font.pixelSize: 12 }
            Text { objectName: "modelDiagnostics"; Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText; text: backend.modelDiagnostics; color: theme.textSecondary; font.pixelSize: 12 }
            Text { text: "Model değişimi yeni sohbet açar."; color: theme.muted; font.pixelSize: 12 }
            Text { text: "OpenAI ses tanıma API · Abonelikten ayrı"; color: theme.textSecondary; font.pixelSize: 12 }
            SettingInput { id: sttKey; maximumLength: 512; objectName: "sttApiKeyInput"; Layout.fillWidth: true; echoMode: TextInput.Password; placeholderText: "OpenAI API anahtarı · ChatGPT aboneliğinden ayrıdır"; selectByMouse: true }
            Flow {
                Layout.fillWidth: true; spacing: 8
                ActionButton { text: "Anahtarı güvenli kaydet"; enabled: !backend.integrations.busy && sttKey.text.length > 0; onClicked: { backend.integrations.saveKey("openai-stt",sttKey.text); sttKey.clear() } }
                ActionButton { text: "API anahtarını kaldır"; quiet: true; enabled: backend.integrations.sttConfigured && !backend.integrations.busy; onClicked: backend.integrations.clearKey("openai-stt") }
            }
            Text { Layout.fillWidth: true; wrapMode: Text.Wrap; color: theme.muted; font.pixelSize: 12; text: backend.integrations.status + "\nÜcretli ses tanıma her kayıt için onay ister." }
        }
    }
}

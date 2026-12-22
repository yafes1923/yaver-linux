import QtQuick
import QtQuick.Layouts

// One subscription provider from "not installed" to "verified", the same in the setup wizard and in Accounts.
Rectangle {
    id: card
    required property string provider      // "codex" | "antigravity_acp"
    required property var app              // backend
    required property var setup            // setupWizard
    property string prefix: ""
    readonly property bool google: provider === "antigravity_acp"
    readonly property var cli: setup && setup.providerClis[provider] ? setup.providerClis[provider] : ({ usable: false, text: "", command: "", error: "", installing: false })
    readonly property bool current: Boolean(app && app.chatProvider === provider)
    readonly property bool signedIn: Boolean(current && app.authenticated)
    readonly property bool signing: Boolean(current && app.loginPending)
    readonly property string tested: current ? app.accountTestState : ""
    Theme { id: theme }
    objectName: prefix + "ProviderCard_" + provider
    Layout.fillWidth: true
    implicitHeight: col.implicitHeight + 24
    radius: 12
    color: current ? theme.selectedBg : theme.surface
    border.color: current ? theme.accent : theme.borderSubtle
    Component.onCompleted: if (setup) setup.readProviderVersions()

    ColumnLayout {
        id: col
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
        spacing: 7
        RowLayout {
            Layout.fillWidth: true
            Text {
                Layout.fillWidth: true; wrapMode: Text.WordWrap
                text: card.google ? "Google hesabı · Gemini (agy)" : "ChatGPT aboneliği (Codex)"
                color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
            }
            Text { text: "Ek API ücreti yok"; color: theme.accentSoft; font.pixelSize: 11 }
        }
        Text {
            objectName: card.prefix + "ProviderProgram_" + card.provider
            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
            text: "Program: " + card.cli.text
            color: card.cli.usable ? theme.textSecondary : theme.warning; font.pixelSize: 12
        }
        Text {
            objectName: card.prefix + "ProviderAccount_" + card.provider
            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
            visible: card.cli.usable
            text: "Hesap: " + (!card.current ? "bu sağlayıcı seçili değil; bağlayınca denetlenir"
                : card.signing ? (card.app.loginVerifying ? "doğrulanıyor…" : "tarayıcıdaki girişi tamamlayın")
                : card.tested === "testing" ? "bağlantı denetleniyor…"
                : card.tested === "ok" ? "bağlı, doğrulandı"
                : card.tested === "quota_limited" ? "bağlı, doğrulandı · abonelik kotası şu an dolu"
                : card.tested.length > 0 ? card.app.accountTestMessage
                : card.signedIn ? "oturum açık, henüz denetlenmedi"
                : card.app.status)
            color: card.tested === "ok" ? theme.success : theme.textSecondary; font.pixelSize: 12
        }
        ColumnLayout {
            visible: Boolean(card.cli.installing)
            Layout.fillWidth: true; spacing: 5
            Text {
                Layout.fillWidth: true; wrapMode: Text.WrapAnywhere; textFormat: Text.PlainText
                text: card.setup ? card.setup.installStage : ""
                color: theme.text; font.pixelSize: 11
            }
            UiProgress { Layout.fillWidth: true; indeterminate: true }
        }
        Text {
            visible: !card.cli.usable && !card.cli.installing && card.cli.error.length > 0
            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
            text: card.cli.error
            color: theme.danger; font.pixelSize: 11
        }
        RowLayout {
            visible: Boolean(card.signing && card.google && card.app.loginCodeRequired)
            Layout.fillWidth: true; spacing: 8
            SettingInput {
                id: code
                objectName: card.prefix + "ProviderCode"
                Layout.fillWidth: true
                maximumLength: 4096; echoMode: TextInput.Password
                enabled: Boolean(card.app && !card.app.loginVerifying)
                placeholderText: "Google'ın verdiği doğrulama kodunu yapıştırın"
                onAccepted: send.clicked()
            }
            ActionButton {
                id: send
                text: "Doğrula"; compact: true; primary: true
                enabled: code.enabled && code.text.trim().length > 0
                onClicked: { var given = code.text; code.clear(); card.app.submitLoginCode(given) }
            }
            onVisibleChanged: if (!visible) code.clear()
        }
        Flow {
            Layout.fillWidth: true; spacing: 8
            ActionButton {
                objectName: card.prefix + "ProviderInstall_" + card.provider
                visible: !card.cli.usable && !card.cli.installing
                text: "Kur"; primary: true; compact: true; consent: true
                hint: "Üreticinin kendi kurulum programını yalnız sizin hesabınıza kurar"
                enabled: Boolean(card.setup && !card.setup.installBusy)
                onClicked: card.setup.installProvider(card.provider)
            }
            ActionButton {
                visible: Boolean(card.cli.installing)
                text: "İptal"; quiet: true; compact: true
                onClicked: card.setup.cancelInstall()
            }
            ActionButton {
                objectName: card.prefix + "ProviderConnect_" + card.provider
                visible: card.cli.usable && !card.signing
                text: card.signedIn ? "Bağlantıyı denetle" : "Hesabı bağla"
                primary: !card.signedIn; compact: true
                enabled: Boolean(card.app && !card.app.busy && !card.app.accountTesting)
                onClicked: card.app.connectProviderAccount(card.provider)
            }
            ActionButton {
                visible: Boolean(card.signing && card.app.loginAvailable)
                text: "Giriş sayfasını aç ↗"; compact: true
                onClicked: card.app.openLogin()
            }
            ActionButton {
                visible: card.signing
                text: "Girişi iptal et"; quiet: true; compact: true
                onClicked: card.app.cancelLogin()
            }
            ActionButton {
                objectName: card.prefix + "ProviderCopy_" + card.provider
                visible: !card.cli.usable && !card.cli.installing
                text: "Terminal komutunu kopyala"; glyph: "copy"; quiet: true; compact: true
                onClicked: card.setup.copyCommand(card.cli.command)
            }
        }
        Text {
            visible: !card.cli.usable && !card.cli.installing
            Layout.fillWidth: true; wrapMode: Text.WrapAnywhere; textFormat: Text.PlainText
            text: card.cli.command
            color: theme.muted; font.pixelSize: 11; font.family: "monospace"
        }
    }
}

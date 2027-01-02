import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// The first start: install, connect an AI, connect a search service, done. Nothing optional and no way around it;
// the full wizard, with everything else, is in Settings.
Item {
    id: setup
    objectName: "firstSetup"
    Theme { id: theme }
    required property var wiz     // setupWizard
    required property var app     // backend
    property int step: 0
    property string waiting: ""   // what follows by itself: "cli", "api", "searchSave", "searchTest"
    property string aiChoice: app && app.chatProvider === "codex" ? "codex" : app && app.chatProvider === "openai_api" ? "openai_api" : "antigravity_acp"
    property string searchState: ""  // "" | "ok" | "later" (saved, the service could not be asked now) | "bad"
    property string searchNote: ""
    property int searchIndex: 0

    readonly property var names: ["Kur", "Yapay zekâ", "Arama", "Hazır"]
    readonly property var keys: app ? app.integrations : null
    readonly property var net: app ? app.network : null
    readonly property var cli: wiz && wiz.providerClis && wiz.providerClis[aiChoice] ? wiz.providerClis[aiChoice] : ({ usable: false, error: "", installing: false })
    readonly property bool current: !!app && app.chatProvider === aiChoice
    readonly property bool signing: current && aiChoice !== "openai_api" && !!app.loginPending
    readonly property var link: wiz && app && current && wiz.connectionSummary ? wiz.connectionSummary(app.chatProvider || "", app.accountTestState || "", !!app.authenticated, !!app.serviceReady, app.apiService || "") : ({ verified: false })
    readonly property bool aiOk: !!link.verified
    readonly property bool apiFree: !!app && app.apiService === "openrouter_free"
    readonly property bool apiKeySaved: !!keys && (apiFree ? keys.openrouterFreeConfigured : keys.openaiApiConfigured)
    readonly property var engines: [
        { id: "tavily", label: "Tavily", url: "https://app.tavily.com" }, { id: "serper", label: "Google (Serper)", url: "https://serper.dev" },
        { id: "exa", label: "Exa", url: "https://dashboard.exa.ai" }, { id: "brave", label: "Brave", url: "https://api-dashboard.search.brave.com" }]
    readonly property var engine: engines[searchIndex]
    readonly property bool searchKeySaved: !!keys && !!keys[engine.id + "Configured"]
    readonly property var lacking: {
        var out = []
        var parts = wiz && wiz.setupParts ? wiz.setupParts : []
        for (var i = 0; i < parts.length; i++) out = out.concat(parts[i].missing)
        return out
    }
    readonly property var notWorking: {  // there, but failed the last check
        var items = step === 3 && wiz && !wiz.verifyBusy && wiz.verificationItems ? wiz.verificationItems : []
        return items.filter(function(i) { return i.status === "fail" }).map(function(i) { return i.title })
    }
    readonly property bool testing: current && app.accountTestState === "testing"

    // The one button: what it says, whether it can be pressed, what it does.
    readonly property var main: {
        if (!wiz || !app) return { text: "Devam", on: false, act: "" }
        if (step === 0) return wiz.setupPartsReady ? { text: "Devam", on: true, act: "next" }
            : { text: wiz.installBusy ? "Kuruluyor…  %" + wiz.installProgress : partsFailed ? "Yeniden dene" : partsByHand ? "Yeniden denetle" : "Kur", on: !wiz.installBusy, act: partsByHand ? "recheck" : "install" }
        if (step === 1) {
            if (aiOk) return { text: "Devam", on: true, act: "next" }
            if (aiChoice === "openai_api") return { text: waiting === "api" || (current && app.busy) ? "Deneniyor…" : "Bağlantıyı dene",
                on: waiting === "" && !!keys && !keys.busy && (aiKey.text.trim().length >= 8 || apiKeySaved), act: "api" }
            if (waiting === "cli" || cli.installing) return { text: "Gereken program kuruluyor…", on: false, act: "" }
            if (signing && app.loginCodeRequired) return { text: app.loginVerifying ? "Doğrulanıyor…" : "Kodu doğrula", on: !app.loginVerifying && code.text.trim().length > 0, act: "code" }
            if (signing) return { text: "Tarayıcıdaki girişi tamamla…", on: false, act: "" }
            if (testing) return { text: "Deneniyor…", on: false, act: "" }
            return { text: current && app.authenticated ? "Bağlantıyı dene" : aiChoice === "codex" ? "ChatGPT ile giriş yap" : "Google ile giriş yap", on: !app.busy && !wiz.installBusy, act: "sign" }
        }
        if (step === 2) return searchState === "ok" || searchState === "later" ? { text: "Devam", on: true, act: "next" }
            : { text: waiting !== "" ? "Deneniyor…" : "Kaydet ve dene", on: waiting === "" && !!keys && !keys.busy && (searchKey.text.trim().length >= 8 || searchKeySaved), act: "search" }
        return { text: wiz.verifyBusy ? "Son denetim yapılıyor…" : "Yaver'i aç", on: !wiz.verifyBusy, act: "finish" }
    }
    readonly property bool partsByHand: {  // nothing left that a press could install
        var parts = wiz && wiz.setupParts ? wiz.setupParts : []
        for (var i = 0; i < parts.length; i++) if (parts[i].state !== "done" && parts[i].state !== "manual") return false
        return parts.length > 0
    }
    readonly property bool partsFailed: {
        var parts = wiz && wiz.setupParts ? wiz.setupParts : []
        for (var i = 0; i < parts.length; i++) if (parts[i].state === "failed") return true
        return false
    }

    function press() {
        if (!main.on) return
        var act = main.act
        if (act === "next") { step = step + 1; if (step === 3) wiz.runVerification() }
        else if (act === "install") wiz.installSetupParts()
        else if (act === "recheck") wiz.refresh()
        else if (act === "sign") {
            if (cli.usable) app.connectProviderAccount(aiChoice)
            else { waiting = "cli"; wiz.installProvider(aiChoice) }
        } else if (act === "code") { var given = code.text; code.clear(); app.submitLoginCode(given) }
        else if (act === "api") {
            app.setChatProvider("openai_api")
            waiting = "api"
            if (aiKey.text.trim().length >= 8) { var k = aiKey.text.trim(); aiKey.clear(); keys.saveKey(apiFree ? "openrouter-free" : "openai-api", k) }
            else follow()
        } else if (act === "search") {
            searchState = ""; searchNote = ""; waiting = "searchSave"
            if (searchKey.text.trim().length >= 8) { var s = searchKey.text.trim(); searchKey.clear(); keys.saveKey(engine.id + "-search", s) }
            else follow()
        } else if (act === "finish") wiz.finish()
    }

    // Goes on by itself after an installation or a saved key, so that one press is enough.
    function follow() {
        if (waiting === "cli" && !wiz.installBusy) {
            waiting = ""
            if (cli.usable) app.connectProviderAccount(aiChoice)
        } else if (waiting === "api" && !keys.busy) {
            waiting = ""
            if (apiKeySaved) app.connectOpenAiApi()
        } else if (waiting === "searchSave" && !keys.busy) {
            if (!searchKeySaved) { waiting = ""; searchState = "bad"; searchNote = keys.status; return }
            if (net.busy) return
            waiting = "searchTest"
            net.checkProvider(engine.id)
        } else if (waiting === "searchTest" && !net.busy) {
            waiting = ""
            var why = net.errorCategory
            searchState = net.exaCheckStatus.length === 0 ? "bad" : why === "" ? "ok"
                : ["auth", "forbidden", "invalid_request", "unknown", "provider"].indexOf(why) < 0 ? "later" : "bad"
            searchNote = searchState === "ok" ? "" : (net.exaCheckStatus || net.status)
        }
    }
    Connections { target: setup.wiz; function onChanged() { setup.follow() } }
    Connections { target: setup.keys; function onChanged() { setup.follow() } }
    Connections { target: setup.net; function onChanged() { setup.follow() } }
    Component.onCompleted: { if (wiz) { wiz.readProviderVersions(); if (wiz.setupPartsReady && lacking.length === 0) step = 1 } forceActiveFocus() }

    component Note: Text {
        Layout.fillWidth: true
        visible: text.length > 0
        wrapMode: Text.WordWrap; textFormat: Text.PlainText
        color: theme.muted; font.pixelSize: 13; lineHeight: 1.25
    }
    component Done: RowLayout {
        property alias text: doneText.text
        Layout.fillWidth: true; spacing: 10
        LineIcon { Layout.preferredWidth: 18; Layout.preferredHeight: 18; kind: "check"; ink: theme.success }
        Text { id: doneText; Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText; color: theme.success; font.pixelSize: 13 }
    }
    component Line: ColumnLayout {
        property alias name: lineName.text
        property alias value: lineValue.text
        property alias tone: lineValue.color
        Layout.fillWidth: true; spacing: 0
        RowLayout {
            Layout.fillWidth: true; Layout.topMargin: 13; Layout.bottomMargin: 13; spacing: 16
            Text { id: lineName; Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText; color: theme.text; font.pixelSize: 15 }
            Text { id: lineValue; textFormat: Text.PlainText; font.pixelSize: 13; color: theme.muted }
        }
        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: theme.borderSubtle }
    }
    component Choice: AbstractButton {
        id: choice
        property string note: ""
        property bool on: false
        Layout.fillWidth: true
        implicitHeight: choiceRow.implicitHeight + (setup.height < 640 ? 18 : 26)
        hoverEnabled: true
        Accessible.role: Accessible.RadioButton
        Accessible.name: text
        Accessible.checked: on
        background: Rectangle {
            radius: 12
            color: choice.on ? theme.selectedBg : choice.hovered ? theme.controlSoft : theme.surface
            border.color: choice.on || choice.activeFocus ? theme.accent : theme.borderSubtle
            Behavior on color { ColorAnimation { duration: 120 } }
        }
        contentItem: Item {
            RowLayout {
                id: choiceRow
                anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: 16; rightMargin: 16 }
                spacing: 14
                Rectangle { implicitWidth: 18; implicitHeight: 18; radius: 9; color: "transparent"; border.width: choice.on ? 6 : 2; border.color: choice.on ? theme.accent : theme.subtle }
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 2
                    Text { Layout.fillWidth: true; text: choice.text; textFormat: Text.PlainText; elide: Text.ElideRight; color: theme.text; font.pixelSize: 15 }
                    Text { Layout.fillWidth: true; text: choice.note; textFormat: Text.PlainText; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 13 }
                }
            }
        }
    }

    Rectangle {
        anchors.fill: parent
        color: theme.sidebar
        MouseArea { anchors.fill: parent; hoverEnabled: true; acceptedButtons: Qt.AllButtons; onWheel: function(wheel) { wheel.accepted = true } }
    }

    Row {
        id: progress
        objectName: "firstSetupSteps"
        anchors { top: parent.top; topMargin: 22; horizontalCenter: parent.horizontalCenter }
        spacing: 22
        Repeater {
            model: setup.names
            delegate: Column {
                id: mark
                required property int index
                required property string modelData
                spacing: 8
                Rectangle { width: Math.max(64, Math.min(120, (setup.width - 140) / 4)); height: 3; radius: 1.5; color: mark.index <= setup.step ? theme.accent : theme.borderSubtle; Behavior on color { ColorAnimation { duration: 220 } } }
                Text { text: mark.modelData; color: mark.index === setup.step ? theme.text : theme.muted; font.pixelSize: 12 }
            }
        }
    }

    Flickable {
        id: scroll
        anchors { left: parent.left; right: parent.right; top: progress.bottom; bottom: parent.bottom; topMargin: 12 }
        clip: true
        contentWidth: width
        contentHeight: Math.max(height, page.implicitHeight + 28)
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: UiScrollBar {}

        ColumnLayout {
            id: page
            width: Math.min(540, scroll.width - 48)
            x: (scroll.width - width) / 2
            y: Math.max(12, (scroll.contentHeight - implicitHeight) / 2 - 20)
            spacing: setup.height < 640 ? 14 : 22

            ColumnLayout {
                Layout.fillWidth: true; spacing: 6
                Text {
                    objectName: "firstSetupTitle"
                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    color: theme.text; font.pixelSize: 22; font.weight: Font.DemiBold
                    text: setup.step === 0 ? "Yaver'i kuralım" : setup.step === 1 ? "Yapay zekâyı bağla" : setup.step === 2 ? "İnternet aramasını aç"
                        : setup.lacking.length + setup.notWorking.length > 0 ? "Yaver açılabilir, ama eksik var" : setup.wiz && setup.wiz.verifyBusy ? "Son denetim" : "Yaver hazır"
                }
                Note {
                    font.pixelSize: 15
                    text: setup.step === 0 ? "Gereken her şey tek seferde kurulur. Parolanı yalnız sistemin kendi penceresi sorar."
                        : setup.step === 1 ? "Birini seç. Sonradan Ayarlar'dan değiştirebilirsin."
                        : setup.step === 2 ? "Güncel bilgi için bir arama anahtarı gerekir. Tavily'nin ücretsiz planı yeter."
                        : setup.lacking.length + setup.notWorking.length > 0 ? (setup.lacking.length > 0 ? "Kurulamayanlar: " + setup.lacking.join(", ") + ". " : "") + (setup.notWorking.length > 0 ? "Çalışmayanlar: " + setup.notWorking.join(", ") + "." : "")
                        : "Kurulum ve bağlantılar denendi."
                }
            }

            ColumnLayout {
                visible: setup.step === 0
                Layout.fillWidth: true; spacing: 0
                Repeater {
                    model: setup.wiz && setup.wiz.setupParts ? setup.wiz.setupParts : []
                    delegate: Line {
                        required property var modelData
                        name: modelData.name
                        value: ({ done: "Kurulu", working: "Kuruluyor…", waiting: "Sırada", failed: "Kurulamadı", manual: "Elle kurulmalı", missing: "Kurulacak" })[modelData.state]
                        tone: modelData.state === "done" ? theme.success : modelData.state === "working" ? theme.accentSoft : modelData.state === "failed" || modelData.state === "manual" ? theme.warning : theme.muted
                    }
                }
                UiProgress { objectName: "firstSetupProgress"; Layout.fillWidth: true; Layout.topMargin: 18; visible: !!setup.wiz && setup.wiz.installBusy; from: 0; to: 100; value: setup.wiz ? setup.wiz.installProgress : 0 }
                Note { Layout.topMargin: 10; text: setup.wiz && setup.wiz.installBusy ? setup.wiz.installStage : "" }
                Note { objectName: "firstSetupInstallError"; Layout.topMargin: 10; color: theme.warning; text: setup.wiz && !setup.wiz.installBusy && setup.partsFailed ? (setup.wiz.lastError || "Kurulamadı: " + setup.lacking.join(", ")) : "" }
                ColumnLayout {
                    objectName: "firstSetupManual"
                    visible: !!setup.wiz && !setup.wiz.installBusy && !!setup.wiz.setupHelp
                    Layout.fillWidth: true; Layout.topMargin: 14; spacing: 8
                    Note { objectName: "firstSetupHelp"; text: setup.wiz && setup.wiz.setupHelp ? setup.wiz.setupHelp : "" }
                    TextEdit {
                        objectName: "firstSetupCommand"
                        Layout.fillWidth: true
                        visible: text.length > 0
                        readOnly: true; selectByMouse: true; wrapMode: TextEdit.WrapAnywhere; textFormat: TextEdit.PlainText
                        text: setup.wiz && setup.wiz.setupCommand ? setup.wiz.setupCommand : ""
                        color: theme.text; selectionColor: theme.accent; font.pixelSize: 13; font.family: "monospace"
                    }
                    Flow {
                        Layout.fillWidth: true; spacing: 8
                        ActionButton { text: "Komutu kopyala"; glyph: "copy"; visible: !!setup.wiz && !!setup.wiz.setupCommand; onClicked: setup.wiz.copyCommand(setup.wiz.setupCommand) }
                        ActionButton { objectName: "firstSetupRecheck"; text: "Yeniden denetle"; glyph: "refresh"; onClicked: setup.wiz.refresh() }
                        ActionButton { objectName: "firstSetupRetry"; text: "Kurmayı yeniden dene"; visible: setup.partsFailed && setup.main.act === "next"; onClicked: setup.wiz.installSetupParts() }
                    }
                }
            }

            ColumnLayout {
                visible: setup.step === 1
                Layout.fillWidth: true; spacing: 10
                enabled: setup.waiting === "" && !setup.signing && !setup.testing
                Repeater {
                    model: [{ id: "antigravity_acp", name: "Google hesabı", note: "Gemini'yi aboneliğinle kullanır, ek ücret yok" },
                            { id: "codex", name: "ChatGPT hesabı", note: "ChatGPT'yi aboneliğinle kullanır, ek ücret yok" },
                            { id: "openai_api", name: "API anahtarı", note: "OpenRouter ya da OpenAI" }]
                    delegate: Choice {
                        required property var modelData
                        objectName: "firstSetupAi_" + modelData.id
                        text: modelData.name; note: modelData.note
                        on: setup.aiChoice === modelData.id
                        onClicked: setup.aiChoice = modelData.id
                    }
                }
            }
            ColumnLayout {
                visible: setup.step === 1 && setup.aiChoice === "openai_api" && !setup.aiOk
                Layout.fillWidth: true; spacing: 8
                Flow {
                    Layout.fillWidth: true; spacing: 8
                    Repeater {
                        model: [{ id: "openrouter_free", name: "OpenRouter · ücretsiz modeller" }, { id: "openai", name: "OpenAI · ücretli" }]
                        delegate: ActionButton {
                            required property var modelData
                            objectName: "firstSetupApi_" + modelData.id
                            text: modelData.name; selected: !!setup.app && (setup.app.apiService === "openrouter_free") === (modelData.id === "openrouter_free")
                            onClicked: setup.app.setApiService(modelData.id)
                        }
                    }
                }
                SettingInput { id: aiKey; objectName: "firstSetupAiKey"; Layout.fillWidth: true; echoMode: TextInput.Password; maximumLength: 512; placeholderText: setup.apiKeySaved ? "Anahtar kayıtlı; değiştirmek için yenisini yapıştır" : "API anahtarını yapıştır"; onAccepted: setup.press() }
            }
            SettingInput { id: code; objectName: "firstSetupCode"; visible: setup.step === 1 && setup.signing && !!setup.app.loginCodeRequired; Layout.fillWidth: true; echoMode: TextInput.Password; maximumLength: 4096; placeholderText: "Google'ın verdiği doğrulama kodunu yapıştır"; onAccepted: setup.press() }
            Flow {
                visible: setup.step === 1 && setup.signing
                Layout.fillWidth: true; spacing: 8
                ActionButton { text: "Giriş sayfasını aç"; visible: setup.signing && !!setup.app.loginAvailable; onClicked: setup.app.openLogin() }
                ActionButton { text: "Girişi iptal et"; quiet: true; onClicked: setup.app.cancelLogin() }
            }
            Done { objectName: "firstSetupAiOk"; visible: setup.step === 1 && setup.aiOk; text: setup.link.title || "Bağlandı" }
            Note {
                objectName: "firstSetupAiNote"
                visible: setup.step === 1 && !setup.aiOk && text.length > 0
                color: theme.warning
                text: !setup.app || setup.step !== 1 ? "" : setup.waiting === "cli" || setup.cli.installing ? (setup.wiz.installStage || "")
                    : setup.aiChoice !== "openai_api" && !setup.cli.usable && setup.cli.error ? setup.cli.error
                    : !setup.current || setup.testing || setup.signing ? ""
                    : setup.aiChoice !== "openai_api" ? (setup.app.accountTestMessage || setup.app.errorMessage || "")
                    : (setup.app.errorMessage || (setup.keys && setup.keys.status ? setup.keys.status : ""))
            }

            ColumnLayout {
                visible: setup.step === 2
                Layout.fillWidth: true; spacing: 12
                Flow {
                    Layout.fillWidth: true; spacing: 8
                    enabled: setup.waiting === ""
                    Repeater {
                        model: setup.engines
                        delegate: ActionButton {
                            required property var modelData
                            required property int index
                            objectName: "firstSetupSearch_" + modelData.id
                            text: modelData.label; selected: setup.searchIndex === index
                            onClicked: { setup.searchIndex = index; setup.searchState = ""; setup.searchNote = ""; searchKey.clear() }
                        }
                    }
                }
                RowLayout {
                    Layout.fillWidth: true; spacing: 8
                    SettingInput { id: searchKey; objectName: "firstSetupSearchKey"; Layout.fillWidth: true; echoMode: TextInput.Password; maximumLength: 512; placeholderText: setup.searchKeySaved ? "Anahtar kayıtlı; değiştirmek için yenisini yapıştır" : setup.engine.label + " anahtarını yapıştır"; onTextEdited: { setup.searchState = ""; setup.searchNote = "" } onAccepted: setup.press() }
                    ActionButton { objectName: "firstSetupGetKey"; text: "Anahtar al"; onClicked: Qt.openUrlExternally(setup.engine.url) }
                }
                Note { text: "Anahtar bu bilgisayarın anahtarlığında saklanır. Deneme bir arama hakkı kullanır." }
                Done { objectName: "firstSetupSearchOk"; visible: setup.searchState === "ok"; text: "Arama çalışıyor." }
                Note { objectName: "firstSetupSearchNote"; color: theme.warning; text: setup.searchState === "later" ? "Anahtar kaydedildi, ama servis şu an denenemedi: " + setup.searchNote : setup.searchNote }
            }

            ColumnLayout {
                visible: setup.step === 3
                Layout.fillWidth: true; spacing: 0
                Line { name: "Program parçaları"; value: setup.lacking.length > 0 ? setup.lacking.length + " eksik" : "Kurulu"; tone: setup.lacking.length > 0 ? theme.warning : theme.success }
                Line { name: "Yapay zekâ"; value: setup.link.provider || "Bağlı değil"; tone: setup.aiOk ? theme.success : theme.warning }
                Line { name: "İnternet araması"; value: setup.engine.label + (setup.searchState === "later" ? " · denenemedi" : ""); tone: setup.searchState === "ok" ? theme.success : theme.warning }
                Note { Layout.topMargin: 16; text: "Ses, hitap şekli ve koruma seçenekleri Ayarlar'da." }
            }

            RowLayout {
                Layout.fillWidth: true; spacing: 10
                ActionButton {
                    objectName: "firstSetupBack"
                    visible: setup.step > 0
                    Layout.preferredHeight: 44; Layout.preferredWidth: 96
                    text: "Geri"
                    enabled: setup.waiting === "" && !setup.signing && !(setup.wiz && setup.wiz.installBusy)
                    onClicked: setup.step = setup.step - 1
                }
                ActionButton {
                    objectName: "firstSetupMain"
                    Layout.fillWidth: true; Layout.preferredHeight: 44
                    id: mainButton
                    text: setup.main.text; enabled: setup.main.on
                    background: Rectangle {
                        radius: 10
                        color: !mainButton.enabled ? theme.controlSoft : mainButton.down ? theme.muted : mainButton.hovered ? theme.textSecondary : theme.text
                        border.width: mainButton.activeFocus ? 2 : 0; border.color: theme.accent
                        Behavior on color { ColorAnimation { duration: 120 } }
                    }
                    contentItem: Text {
                        text: mainButton.text; textFormat: Text.PlainText
                        horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight
                        color: mainButton.enabled ? theme.sidebar : theme.muted
                        font.pixelSize: 15; font.weight: Font.DemiBold
                    }
                    onClicked: setup.press()
                }
            }
        }
    }
}

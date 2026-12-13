import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    Theme { id: theme }
    objectName: "tasksPage"; spacing: 12
    Text { Layout.fillWidth: true; text: "Gerçekleştirilen işlemler"; color: theme.text; font.pixelSize: 19; font.weight: Font.DemiBold }
    Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12; text: "Yaver’in bu bilgisayarda yaptığı işlemler, zamanları ve sonuçları. Yeni işlemler sohbetten veya aşağıdan hazırlanabilir." }
    RowLayout {
        SettingInput {
            id: request; objectName: "actionRequest"; Layout.fillWidth: true
            placeholderText: "Disk kullanımını göster / Steam'i aç / Sistemi güncelle"; maximumLength: 3000
            onAccepted: { if (!backend.actions.busy && !backend.packages.busy && text.trim().length > 0) backend.prepareTask(text) }
        }
        ActionButton {
            objectName: "planAction"; text: "Plan oluştur"
            enabled: !backend.actions.busy && !backend.packages.busy && request.text.trim().length > 0
            onClicked: backend.prepareTask(request.text)
        }
    }
    Text {
        objectName: "actionStatus"
        Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText; color: theme.accentSoft; font.pixelSize: 12
        visible: !!backend.actions.preview.id || backend.actions.busy || (backend.actions.status.length > 0 && !backend.actions.status.startsWith("Açık kullanıcı isteğinden"))
        text: backend.actions.status
    }
    RowLayout {
        visible: backend.actions.applicationChoices.length > 0
        ComboBox { id: appChoice; objectName: "applicationChoice"; Layout.fillWidth: true; model: backend.actions.applicationChoices; textRole: "label"; currentIndex: -1 }
        ActionButton { objectName: "chooseApplication"; text: backend.actions.choiceKind === "oyun" ? "Bu oyunu seç" : "Bu uygulamayı seç"; enabled: appChoice.currentIndex >= 0; onClicked: backend.actions.chooseApplication(appChoice.currentIndex) }
        ActionButton { objectName: "cancelApplicationChoice"; text: "Seçimi iptal et"; onClicked: backend.actions.cancel() }
    }
    PackageReview { Layout.fillWidth: true }
    ScrollView {
        Layout.fillWidth: true; Layout.fillHeight: true; contentWidth: availableWidth; clip: true
        ColumnLayout {
            width: parent.width; spacing: 12
            Rectangle {
                Layout.fillWidth: true; visible: !!backend.desktopTasks.plan.id; implicitHeight: workflowDetails.implicitHeight + 28
                radius: 12; color: theme.surface; border.color: theme.border
                ColumnLayout {
                    id: workflowDetails; anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 14
                    Text { Layout.fillWidth: true; color: theme.text; wrapMode: Text.WordWrap; text: (backend.desktopTasks.plan.title || "") + " · " + backend.desktopTasks.state }
                    Text { Layout.fillWidth: true; color: theme.accentSoft; wrapMode: Text.WordWrap; text: backend.desktopTasks.status }
                    Repeater { model: backend.desktopTasks.steps; delegate: Text { required property var modelData; Layout.fillWidth: true; color: theme.muted; wrapMode: Text.WordWrap; text: modelData.title + " · " + modelData.state } }
                    RowLayout {
                        visible: backend.desktopTasks.choices.length > 0
                        ComboBox { id: recipientChoice; objectName: "recipientChoice"; Layout.fillWidth: true; model: backend.desktopTasks.choices; textRole: "label"; currentIndex: -1 }
                        ActionButton { objectName: "chooseRecipient"; text: "Bu alıcıyı seç"; enabled: recipientChoice.currentIndex >= 0; onClicked: backend.desktopTasks.choose(recipientChoice.currentIndex) }
                    }
                    Text { Layout.fillWidth: true; textFormat: Text.PlainText; color: theme.warning; wrapMode: Text.WordWrap; text: "Alıcı: " + (backend.desktopTasks.requestedReview.recipient || "Doğrulanmadı") }
                    TextArea { objectName: "messageReview"; Layout.fillWidth: true; readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap; textFormat: TextEdit.PlainText; text: backend.desktopTasks.requestedReview.text || ""; visible: text.length > 0; color: theme.text; background: Rectangle { color: theme.inputBg; radius: 6 } }
                    Text { Layout.fillWidth: true; color: theme.muted; wrapMode: Text.WordWrap; text: "Taslak RAM'dedir; gerçek gönderim bu sürümde kapalı. Doğrulanmış adaptör olmadan gönderildi denmez." }
                    RowLayout {
                        ActionButton { objectName: "startWorkflow"; text: "Adımlı görevi başlat"; enabled: backend.desktopTasks.canStart; onClicked: backend.desktopTasks.start() }
                        ActionButton { objectName: "approveWorkflow"; consent: true; text: "Alıcı / metni onayla"; visible: backend.desktopTasks.state === "Onay bekliyor"; enabled: backend.mode !== "Sadece Öneri"; onClicked: workflowConsent.open() }
                        ActionButton { objectName: "cancelWorkflow"; text: "Görevi iptal et"; onClicked: backend.desktopTasks.cancel() }
                    }
                }
            }
            Rectangle {
                Layout.fillWidth: true; visible: !!backend.actions.preview.id
                implicitHeight: preview.implicitHeight + 32; radius: 12; color: theme.surface; border.color: theme.border
                ColumnLayout {
                    id: preview; anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 16; spacing: 10
                    Text { Layout.fillWidth: true; text: (backend.actions.preview.title || "") + " · " + (backend.actions.preview.state || ""); color: theme.text; font.pixelSize: 17; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                    Text { objectName: "actionRisk"; text: backend.actions.preview.risk || ""; color: theme.warning; textFormat: Text.PlainText }
                    TextArea { objectName: "actionCommand"; Layout.fillWidth: true; readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap; textFormat: TextEdit.PlainText; text: backend.actions.preview.command || ""; color: theme.accentSoft; font.family: "monospace"; background: Rectangle { color: theme.codeBg; radius: 6 } }
                    Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; textFormat: Text.PlainText; text: (backend.actions.preview.note || "") + "\nİzin: " + (backend.actions.preview.permission || "") + "\nEtkilenen dosyalar: " + (backend.actions.preview.files || "") + "\nServisler: " + (backend.actions.preview.services || "") }
                    Repeater {
                        model: backend.actions.preview.update ? backend.actions.preview.update.packages : []
                        delegate: Text { required property var modelData; Layout.fillWidth: true; textFormat: Text.PlainText; color: theme.textSecondary; wrapMode: Text.WordWrap; text: modelData.name + ": " + modelData.old + " → " + modelData.new }
                    }
                    Text {
                        objectName: "actionNextStepHint"
                        Layout.fillWidth: true; wrapMode: Text.WordWrap; font.pixelSize: 12; textFormat: Text.PlainText
                        color: backend.actions.preview.riskNumber === 0 ? theme.success : theme.warning
                        visible: backend.actions.preview.riskNumber === 0 || (backend.actions.preview.riskNumber === 1 && backend.mode === "Sadece Öneri")
                        text: backend.actions.preview.riskNumber === 0
                            ? "Güvenli salt okunur işlem; aşağıdan doğrudan çalıştırabilirsin."
                            : "Uygulama veya konum açmak için Tam Yetki moduna geçip planı yeniden oluştur."
                    }
                    CheckBox {
                        id: sessionDesktopPerm
                        objectName: "sessionDesktopPermission"
                        visible: backend.actions.preview.riskNumber === 1 && backend.mode !== "Sadece Öneri"
                        text: "Bu oturumda uygulama açmaya izin ver (her hedef ayrıca onaylanır)"
                        checked: backend.actions.desktopAllowed
                        onToggled: backend.actions.setDesktopAllowed(checked)
                    }
                    RowLayout {
                        ActionButton { objectName: "copyActionCommand"; text: "Komutu kopyala"; onClicked: backend.actions.copyCommand() }
                        ActionButton { objectName: "executeAction"; text: "Salt okunur işlemi çalıştır"; visible: backend.actions.preview.riskNumber === 0; enabled: backend.actions.canExecute; onClicked: backend.actions.execute() }
                        ActionButton { objectName: "approveAction"; consent: true; text: backend.actions.preview.action === "desktop.close" ? "Yalnız bu pencereyi kapatmayı onayla" : "Onayla ve yalnız bu hedefi aç"; visible: backend.actions.preview.riskNumber === 1; enabled: backend.actions.canExecute && backend.actions.desktopAllowed; onClicked: actionConsent.open() }
                        ActionButton { objectName: "rejectAction"; text: "Reddet"; enabled: !backend.actions.busy; onClicked: backend.actions.reject() }
                        ActionButton { objectName: "cancelAction"; text: "Çalışan işlemi durdur"; enabled: backend.actions.busy; onClicked: backend.actions.cancel() }
                        BusyIndicator { running: backend.actions.busy; visible: running; Layout.preferredWidth: 24; Layout.preferredHeight: 24 }
                    }
                }
            }
            Text { text: backend.actions.history.length > 0 ? "Son işlemler" : "Henüz kaydedilmiş bir işlem yok."; color: theme.muted; font.pixelSize: 12; font.weight: Font.DemiBold }
            TextArea { objectName: "actionOutput"; Layout.fillWidth: true; visible: text.length > 0; readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap; textFormat: TextEdit.PlainText; text: backend.actions.output; color: theme.textSecondary; background: Rectangle { color: theme.codeBg; radius: 6 } }
            Repeater {
                model: backend.actions.history
                delegate: Rectangle {
                    required property var modelData
                    objectName: "taskHistoryCard"
                    Layout.fillWidth: true; implicitHeight: entry.implicitHeight + 24; radius: 12; color: theme.surface; border.color: theme.border
                    ColumnLayout {
                        id: entry; anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 14; spacing: 5
                        RowLayout {
                            Layout.fillWidth: true; spacing: 8
                            Rectangle {
                                width: 8; height: 8; radius: 4
                                color: modelData.displayStatusKind === "success" ? theme.success
                                     : modelData.displayStatusKind === "error" ? theme.danger
                                     : modelData.displayStatusKind === "cancelled" ? theme.subtle
                                     : theme.warning
                            }
                            Text {
                                Layout.fillWidth: true
                                text: modelData.displayTitle || modelData.title || ""
                                color: theme.text; font.pixelSize: 14; font.weight: Font.DemiBold
                                wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }
                        }
                        Text {
                            Layout.fillWidth: true
                            text: (modelData.displayTime || modelData.time || "") + " · " + (modelData.displayState || modelData.state || "")
                            color: modelData.displayStatusKind === "success" ? theme.success
                                 : modelData.displayStatusKind === "error" ? theme.danger
                                 : theme.muted
                            font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                        Text {
                            visible: (modelData.displayNote || "").length > 0
                            Layout.fillWidth: true
                            text: modelData.displayNote || ""
                            color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                    }
                }
            }
        }
    }
    UiDialog {
        id: workflowConsent; objectName: "workflowConsent"; parent: Overlay.overlay; modal: true; anchors.centerIn: parent; width: 540
        property string planId: ""
        onOpened: planId = backend.desktopTasks.plan.id || ""
        title: "Yalnız bu alıcı ve metin için onay"
        ColumnLayout {
            Layout.fillWidth: true; spacing: 14
            Text { Layout.fillWidth: true; text: (backend.desktopTasks.review.recipient || "Alıcı doğrulanmadı") + "\n\n" + (backend.desktopTasks.review.text || "") + "\n\nBu onay başka alıcı/metne taşınmaz. Gerçek gönderim kapalıdır."; textFormat: Text.PlainText; wrapMode: Text.WordWrap; color: theme.textSecondary }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Item { Layout.fillWidth: true }
                ActionButton { text: "Vazgeç"; quiet: true; onClicked: { backend.desktopTasks.cancel(); workflowConsent.close() } }
                ActionButton { text: "Onayla"; primary: true; consent: true; onClicked: { if (workflowConsent.planId === backend.desktopTasks.plan.id) backend.desktopTasks.approve(workflowConsent.planId); workflowConsent.close() } }
            }
        }
    }
    UiDialog {
        id: actionConsent; objectName: "actionConsent"; parent: Overlay.overlay; modal: true; anchors.centerIn: parent; width: 540
        property string planId: ""
        onOpened: planId = backend.actions.preview.id || ""
        title: "Yalnız bu uygulama / konum için onay"
        ColumnLayout {
            Layout.fillWidth: true; spacing: 14
            Text { Layout.fillWidth: true; text: (backend.actions.preview.command || "") + "\n\nUygulama kendi verilerini ve ağ bağlantısını kullanabilir. Onay tek kullanımlıktır; program/konum değişirse yeniden plan gerekir."; textFormat: Text.PlainText; wrapMode: Text.WordWrap; color: theme.textSecondary }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Item { Layout.fillWidth: true }
                ActionButton { text: "Vazgeç"; quiet: true; onClicked: { backend.actions.reject(); actionConsent.close() } }
                ActionButton { text: "Onayla"; primary: true; consent: true; onClicked: { if (actionConsent.planId === backend.actions.preview.id) backend.actions.approve(); actionConsent.close() } }
            }
        }
    }
}

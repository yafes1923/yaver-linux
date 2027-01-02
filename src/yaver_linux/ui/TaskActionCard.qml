import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: taskCardRoot
    Theme { id: theme }
    objectName: "chatTaskActionCard"
    spacing: 8
    readonly property bool hasPendingAction: backend.actions.active && !!backend.actions.preview.id
    readonly property bool hasChoices: backend.actions.applicationChoices.length > 0
    readonly property var pkgSuggestion: backend.actions.packageSuggestion || ({})
    readonly property bool hasPackageSuggestion: !!backend.actions.hasPackageSuggestion
    readonly property bool hasWorkflow: backend.desktopTasks.active
    readonly property bool hasAgentPlan: !!backend.agent && backend.agent.active
    readonly property bool showStatus: hasPendingAction || backend.actions.busy || (backend.actions.status.length > 0 && !backend.actions.status.startsWith("Açık kullanıcı isteğinden"))
    visible: hasPendingAction || hasChoices || hasPackageSuggestion || hasWorkflow || hasAgentPlan

    ApprovalCard {
        objectName: "agentPlanCard"
        Layout.fillWidth: true
        visible: taskCardRoot.hasAgentPlan
        title: (backend.agent && backend.agent.plan.title) ? backend.agent.plan.title : "Ajan görevi"
        stage: backend.agent ? backend.agent.displayState : ""
        copyDetails: backend.agent ? backend.agent.status : ""
        privileged: backend.agent && (backend.agent.plan.riskNumber || 0) > 0
        glyph: privileged ? "shield" : "terminal"

        StatusBadge {
            objectName: "agentPlanRisk"
            Layout.fillWidth: true
            visible: text.length > 0
            text: (backend.agent && backend.agent.plan.risk) ? backend.agent.plan.risk : ""
            tone: (backend.agent && (backend.agent.plan.riskNumber || 0) >= 2) ? "warning" : ""
        }
        Text {
            objectName: "agentPlanStatus"
            Layout.fillWidth: true
            color: theme.textSecondary
            font.pixelSize: 12
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            text: backend.agent ? backend.agent.status : ""
        }
        UiProgress {
            objectName: "agentPlanProgress"
            Layout.fillWidth: true
            visible: backend.agent && backend.agent.busy && backend.agent.steps.length > 1
            value: backend.agent ? backend.agent.progress : 0
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 4
            visible: backend.agent && backend.agent.steps.length > 0
            Repeater {
                model: backend.agent ? backend.agent.steps : []
                delegate: RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    spacing: 6
                    Rectangle {
                        width: 7; height: 7; radius: 3.5
                        color: modelData.state === "completed" ? theme.success
                             : (modelData.state === "failed" || modelData.state === "timed_out") ? theme.danger
                             : modelData.state === "running" ? theme.accent
                             : theme.subtle
                    }
                    Text {
                        Layout.fillWidth: true
                        color: modelData.state === "running" ? theme.text : theme.textSecondary
                        font.pixelSize: 12
                        wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
                        text: modelData.index + ". " + modelData.title + " · " + modelData.displayState
                    }
                }
            }
        }
        DetailsSection {
            objectName: "agentPlanTechnicalDetails"
            Layout.fillWidth: true
            visible: backend.agent && !!backend.agent.plan.command
            title: "Teknik ayrıntılar"
            Text {
                Layout.fillWidth: true
                wrapMode: Text.Wrap
                color: theme.muted
                font.pixelSize: 12
                textFormat: Text.PlainText
                text: "İzin: " + (backend.agent.plan.permission || "—")
                    + "\nÖnizleme: " + (backend.agent.plan.command || "—")
                    + (backend.agent.plan.files ? "\nEtkilenen alanlar: " + backend.agent.plan.files : "")
            }
        }
        Flow {
            Layout.fillWidth: true
            spacing: 8
            ActionButton {
                objectName: "approveAgentPlan"
                primary: true
                tone: "root"
                implicitHeight: 32
                text: "Onayla ve çalıştır"
                visible: backend.agent && backend.agent.canApprove
                enabled: backend.agent && backend.agent.canApprove
                onClicked: backend.agent.approvePlan(backend.agent.plan.digest || "")
            }
            ActionButton {
                objectName: "rejectAgentPlan"
                quiet: true
                implicitHeight: 32
                text: "Reddet"
                visible: backend.agent && backend.agent.canApprove
                enabled: backend.agent && !backend.agent.busy
                onClicked: backend.agent.rejectPlan()
            }
            ActionButton {
                objectName: "cancelAgentPlan"
                quiet: true
                implicitHeight: 32
                text: "İşlemi durdur"
                visible: backend.agent && backend.agent.busy
                enabled: backend.agent && backend.agent.busy
                onClicked: backend.agent.cancel()
            }
            UiBusy {
                running: backend.agent && backend.agent.busy
                visible: running
                Layout.preferredWidth: 22
                Layout.preferredHeight: 22
            }
        }
    }

    StatusBadge {
        objectName: "actionStatus"
        Layout.fillWidth: true
        visible: taskCardRoot.showStatus && !taskCardRoot.hasPendingAction && !taskCardRoot.hasAgentPlan
        text: backend.actions.status
    }

    RowLayout {
        Layout.fillWidth: true
        visible: taskCardRoot.hasChoices
        UiCombo { label: "Uygulama"
            id: appChoice
            objectName: "applicationChoice"
            Layout.fillWidth: true
            model: backend.actions.applicationChoices
            textRole: "label"
            currentIndex: -1
        }
        ActionButton {
            objectName: "chooseApplication"
            text: backend.actions.choiceKind === "oyun" ? "Bu oyunu seç" : "Bu uygulamayı seç"
            enabled: appChoice.currentIndex >= 0
            onClicked: backend.actions.chooseApplication(appChoice.currentIndex)
        }
        ActionButton {
            objectName: "cancelApplicationChoice"
            text: "Seçimi iptal et"
            quiet: true
            onClicked: backend.actions.cancel()
        }
    }

    ApprovalCard {
        objectName: "packageSuggestionCard"
        Layout.fillWidth: true
        visible: taskCardRoot.hasPackageSuggestion
        title: (taskCardRoot.pkgSuggestion && taskCardRoot.pkgSuggestion.text) ? taskCardRoot.pkgSuggestion.text : "Paket önerisi"
        glyph: "layers"
        privileged: false
        Flow {
            Layout.fillWidth: true
            spacing: 8
            ActionButton {
                objectName: "acceptPackageSuggestion"
                primary: true
                implicitHeight: 32
                text: (taskCardRoot.pkgSuggestion && taskCardRoot.pkgSuggestion.buttonText) ? taskCardRoot.pkgSuggestion.buttonText : "Evet"
                onClicked: backend.actions.acceptPackageSuggestion()
            }
            ActionButton {
                objectName: "dismissPackageSuggestion"
                quiet: true
                implicitHeight: 32
                text: "İptal"
                onClicked: backend.actions.dismissPackageSuggestion()
            }
        }
    }

    ApprovalCard {
        Layout.fillWidth: true
        visible: taskCardRoot.hasWorkflow
        title: backend.desktopTasks.plan.title || "Adımlı işlem"
        stage: backend.desktopTasks.state
        privileged: true
        Text { Layout.fillWidth: true; color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; text: backend.desktopTasks.status; textFormat: Text.PlainText }
        DetailsSection {
            Layout.fillWidth: true
            visible: backend.desktopTasks.steps.length > 0
            title: "İşlem adımları"
            Repeater {
                model: backend.desktopTasks.steps
                delegate: Text { required property var modelData; Layout.fillWidth: true; color: theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap; text: modelData.title + " · " + modelData.state; textFormat: Text.PlainText }
            }
        }
        RowLayout {
            visible: backend.desktopTasks.choices.length > 0
            UiCombo { label: "Alıcı"; id: recipientChoice; objectName: "recipientChoice"; Layout.fillWidth: true; model: backend.desktopTasks.choices; textRole: "label"; currentIndex: -1 }
            ActionButton { objectName: "chooseRecipient"; text: "Bu alıcıyı seç"; enabled: recipientChoice.currentIndex >= 0; onClicked: backend.desktopTasks.choose(recipientChoice.currentIndex) }
        }
        Text { Layout.fillWidth: true; textFormat: Text.PlainText; color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; text: "Alıcı: " + (backend.desktopTasks.requestedReview.recipient || "Doğrulanmadı") }
        SettingArea {
            objectName: "messageReview"
            Layout.fillWidth: true
            readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap; textFormat: TextEdit.PlainText
            text: backend.desktopTasks.requestedReview.text || ""
            visible: text.length > 0
            color: theme.text
        }
        Text { Layout.fillWidth: true; color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; text: "Taslak RAM'dedir; gerçek gönderim bu sürümde kapalı. Doğrulanmış adaptör olmadan gönderildi denmez." }
        Flow {
            Layout.fillWidth: true; spacing: 8
            ActionButton { objectName: "startWorkflow"; text: "Adımlı görevi başlat"; visible: backend.desktopTasks.requiresSecondConsent !== false; enabled: backend.desktopTasks.canStart; onClicked: backend.desktopTasks.start() }
            ActionButton {
                objectName: "approveWorkflow"; consent: true; text: "Alıcı / metni onayla"; primary: true
                visible: backend.desktopTasks.state === "Onay bekliyor" && backend.desktopTasks.requiresSecondConsent !== false
                enabled: backend.mode !== "Sadece Öneri"
                onClicked: {
                    var pid = backend.desktopTasks.plan.id || ""
                    if (!pid) return
                    if (backend.desktopTasks.requiresSecondDialog) {
                        workflowConsent.open()
                    } else {
                        workflowConsent.planId = pid
                        if (workflowConsent.planId === backend.desktopTasks.plan.id) backend.desktopTasks.approve(pid)
                    }
                }
            }
            Text {
                objectName: "workflowAutoInfo"
                visible: backend.desktopTasks.requiresSecondConsent === false && backend.mode !== "Sadece Öneri"
                color: theme.textSecondary
                font.pixelSize: 12
                textFormat: Text.PlainText
                text: "Tam Yetki: işlem onay beklenmeden başlatıldı."
            }
            ActionButton { objectName: "cancelWorkflow"; text: "Görevi iptal et"; quiet: true; onClicked: backend.desktopTasks.cancel() }
        }
    }

    ApprovalCard {
        Layout.fillWidth: true
        visible: taskCardRoot.hasPendingAction
        title: backend.actions.preview.title || "Bilgisayar işlemi"
        privileged: backend.actions.preview.riskNumber > 0
        glyph: privileged ? "shield" : "terminal"
        stage: backend.actions.preview.state || ""
        copyDetails: backend.actions.preview.command || backend.actions.status || stage
        StatusBadge {
            objectName: "actionRisk"
            Layout.fillWidth: true
            text: backend.actions.preview.risk || ""
            visible: text.length > 0
            tone: backend.actions.preview.riskNumber >= 2 ? "warning" : ""
        }
        CommandField {
            objectName: "actionCommand"
            Layout.fillWidth: true
            text: backend.actions.preview.command || ""
            copyObjectName: "copyActionCommand"
        }
        Text {
            Layout.fillWidth: true; wrapMode: Text.Wrap; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText
            text: backend.actions.preview.note || ""
            visible: text.length > 0
        }
        DetailsSection {
            objectName: "actionTechnicalDetails"
            Layout.fillWidth: true
            visible: (backend.actions.preview.permission || "").length > 0
                || (backend.actions.preview.files || []).length > 0
                || (backend.actions.preview.services || []).length > 0
            Text {
                Layout.fillWidth: true; wrapMode: Text.Wrap; color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText
                text: "İzin: " + (backend.actions.preview.permission || "—")
                    + ((backend.actions.preview.files || []).length > 0 ? "\nDosyalar: " + backend.actions.preview.files : "")
                    + ((backend.actions.preview.services || []).length > 0 ? "\nServisler: " + backend.actions.preview.services : "")
            }
        }
        Text {
            objectName: "actionNextStepHint"
            Layout.fillWidth: true; wrapMode: Text.WordWrap; font.pixelSize: 12; textFormat: Text.PlainText
            color: backend.actions.preview.riskNumber === 0 ? theme.muted : theme.warning
            visible: backend.actions.preview.riskNumber === 0 || (backend.actions.preview.riskNumber === 1 && backend.mode === "Sadece Öneri")
            text: backend.actions.preview.riskNumber === 0
                ? "Güvenli salt okunur işlem; aşağıdan doğrudan çalıştırabilirsin."
                : "Uygulama veya konum açmak için Tam Yetki moduna geçip isteği yinele."
        }
        UiCheck {
            id: sessionDesktopPerm
            objectName: "sessionDesktopPermission"
            visible: backend.actions.preview.riskNumber === 1 && backend.mode !== "Sadece Öneri"
            text: "Bu oturumda uygulama açmaya izin ver (her hedef ayrıca onaylanır)"
            checked: backend.actions.desktopAllowed
            onToggled: backend.actions.setDesktopAllowed(checked)
        }
        Flow {
            Layout.fillWidth: true; spacing: 8
            ActionButton { objectName: "executeAction"; text: "Salt okunur işlemi çalıştır"; implicitHeight: 32; visible: backend.actions.preview.riskNumber === 0; enabled: backend.actions.canExecute; onClicked: backend.actions.execute() }
            ActionButton {
                objectName: "approveAction"; primary: true; tone: "root"
                text: backend.actions.preview.action === "desktop.close" ? "Yalnız bu pencereyi kapatmayı onayla" : "Onayla ve yalnız bu hedefi aç"
                implicitHeight: 32
                visible: backend.actions.preview.riskNumber === 1 && backend.actions.requiresSecondConsent !== false
                enabled: backend.actions.canExecute && backend.actions.desktopAllowed
                onClicked: {
                    var pid = backend.actions.preview.id || ""
                    if (!pid) return
                    if (backend.actions.requiresSecondDialog) {
                        actionConsent.open()
                    } else {
                        actionConsent.planId = pid
                        if (actionConsent.planId === backend.actions.preview.id) backend.actions.approve()
                    }
                }
            }
            Text {
                objectName: "actionAutoInfo"
                visible: backend.actions.preview.riskNumber === 1 && backend.actions.requiresSecondConsent === false && backend.mode !== "Sadece Öneri"
                color: theme.textSecondary
                font.pixelSize: 12
                textFormat: Text.PlainText
                text: "Tam Yetki: bilgi kartı — ek onay gerekmeden başlatıldı."
            }
            ActionButton { objectName: "rejectAction"; text: "Vazgeç"; quiet: true; implicitHeight: 32; enabled: !backend.actions.busy; onClicked: backend.actions.reject() }
            ActionButton { objectName: "cancelAction"; text: "Çalışan işlemi durdur"; implicitHeight: 32; visible: backend.actions.busy; enabled: backend.actions.busy; onClicked: backend.actions.cancel() }
            UiBusy { running: backend.actions.busy; visible: running; Layout.preferredWidth: 22; Layout.preferredHeight: 22 }
        }
    }

    UiDialog {
        id: workflowConsent; objectName: "workflowConsent"; parent: Overlay.overlay; modal: true; anchors.centerIn: parent; preferredWidth: 540
        property string planId: ""
        onAboutToShow: planId = backend.desktopTasks.plan.id || ""
        title: "Yalnız bu alıcı ve metin için onay"
        hasActions: true
        onAccepted: { if (planId === backend.desktopTasks.plan.id) backend.desktopTasks.approve(planId) }
        onRejected: backend.desktopTasks.cancel()
        contentItem: Text { text: (backend.desktopTasks.review.recipient || "Alıcı doğrulanmadı") + "\n\n" + (backend.desktopTasks.review.text || "") + "\n\nBu onay başka alıcı/metne taşınmaz. Gerçek gönderim kapalıdır."; textFormat: Text.PlainText; wrapMode: Text.WordWrap; color: theme.textSecondary }
    }

    UiDialog {
        id: actionConsent; tone: "root"; glyph: "shield"; confirmText: "Onayla ve çalıştır"; objectName: "actionConsent"; parent: Overlay.overlay; modal: true; anchors.centerIn: parent; preferredWidth: 540
        property string planId: ""
        onAboutToShow: planId = backend.actions.preview.id || ""
        title: "Yalnız bu uygulama / konum için onay"
        hasActions: true
        onAccepted: { if (planId === backend.actions.preview.id) backend.actions.approve() }
        onRejected: backend.actions.reject()
        contentItem: ColumnLayout {
            spacing: 8
            CommandField {
                Layout.fillWidth: true
                text: backend.actions.preview.command || ""
            }
            Text {
                Layout.fillWidth: true
                text: "Uygulama kendi verilerini ve ağ bağlantısını kullanabilir. Bu onay yalnızca gösterilen uygulama veya konum için geçerlidir."
                textFormat: Text.PlainText; wrapMode: Text.Wrap; color: theme.textSecondary
            }
        }
    }
}

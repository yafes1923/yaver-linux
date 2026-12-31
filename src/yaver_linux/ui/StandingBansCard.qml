import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// The owner's lasting bans, one by one. Only a physical press takes one back; nothing here is a tool of the assistant.
SurfaceCard {
    id: card
    objectName: "standingBansCard"
    property var bridge: null
    property bool showAll: false
    readonly property int firstCount: 12
    readonly property var bans: bridge ? bridge.bans : []
    readonly property var shown: showAll ? bans : bans.slice(0, firstCount)
    implicitHeight: column.implicitHeight + 36
    Component.onCompleted: if (visible && bridge) bridge.refresh()
    onVisibleChanged: if (visible && bridge) bridge.refresh()
    Theme { id: theme }

    UiDialog {
        id: confirm
        objectName: "confirmLiftBanDialog"
        property int banId: 0
        property string banText: ""
        parent: Overlay.overlay
        anchors.centerIn: parent
        title: "Bu yasak kaldırılsın mı?"
        glyph: "shield"
        tone: "warning"
        footer: UiDialogActions {
            ActionButton { objectName: "keepBanBtn"; text: "Vazgeç"; onClicked: confirm.reject() }
            ActionButton {
                objectName: "confirmLiftBanBtn"
                text: "Yasağı kaldır"
                tone: "danger"; primary: true; consent: true
                onClicked: confirm.accept()
            }
        }
        onAccepted: if (card.bridge) card.bridge.takeBack(banId, banText)
        ColumnLayout {
            width: parent ? parent.width : 420
            spacing: 10
            Text {
                Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                maximumLineCount: 12; elide: Text.ElideRight
                color: theme.text; font.pixelSize: theme.fontBody; font.weight: Font.DemiBold
                text: "“" + confirm.banText + "”"
            }
            Text {
                Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                color: theme.textSecondary; font.pixelSize: theme.fontBody
                text: "Bundan sonra sen istersen Yaver bunu yapabilir; riskli işlemlerde yine onayını alır. Diğer yasakların değişmez."
            }
        }
    }

    ColumnLayout {
        id: column
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: 18
        spacing: 10
        Text { text: "Koyduğun yasaklar"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
        Text {
            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
            color: theme.muted; font.pixelSize: 12
            text: "“Asla”, “bir daha” gibi sözlerin her sohbette ve otomasyonda geçerlidir. Bir yasağı yalnız sen kaldırabilirsin: buradan ya da sohbette açıkça yazarak."
        }
        Text {
            objectName: "standingBansStatus"
            visible: text.length > 0
            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
            color: card.bridge && card.bridge.failed ? theme.warning : theme.success; font.pixelSize: 12
            text: card.bridge ? card.bridge.status : ""
        }
        Text {
            objectName: "standingBansEmpty"
            visible: card.bridge && !card.bridge.failed && card.bans.length === 0
            text: "Şu anda geçerli bir yasağın yok."; color: theme.textSecondary; font.pixelSize: theme.fontBody
        }
        Repeater {
            model: card.shown
            delegate: Rectangle {
                id: row
                required property var modelData
                required property int index
                objectName: "standingBan_" + index
                Layout.fillWidth: true
                implicitHeight: rowLayout.implicitHeight + 16
                radius: theme.radiusControl; color: theme.surface; border.color: theme.borderSubtle
                RowLayout {
                    id: rowLayout
                    anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                    anchors.margins: 8
                    spacing: 8
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            objectName: "standingBanText_" + row.index
                            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            maximumLineCount: 4; elide: Text.ElideRight
                            color: theme.text; font.pixelSize: theme.fontBody
                            text: "“" + row.modelData.text + "”"
                        }
                        Text {
                            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            color: theme.muted; font.pixelSize: 12
                            text: row.modelData.detail
                        }
                    }
                    ActionButton {
                        objectName: "liftBanBtn_" + row.index
                        text: "Kaldır"
                        hint: "Bu yasağı kaldırmak için onay iste"
                        compact: true; tone: "danger"; consent: true
                        onClicked: { confirm.banId = row.modelData.id; confirm.banText = row.modelData.text; confirm.open() }
                    }
                }
            }
        }
        ActionButton {
            objectName: "showAllBansBtn"
            visible: card.bans.length > card.firstCount
            quiet: true
            text: card.showAll ? "Daha az göster" : "Tümünü göster (" + card.bans.length + ")"
            onClicked: card.showAll = !card.showAll
        }
    }
}

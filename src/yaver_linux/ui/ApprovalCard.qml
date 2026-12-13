import QtQuick
import QtQuick.Layouts

SurfaceCard {
    id: card
    Theme { id: theme }
    default property alias body: details.data
    property string title: ""
    property string glyph: "tasks"
    property string stage: ""
    property bool privileged: false
    property string copyDetails: ""
    implicitHeight: layout.implicitHeight + 2 * theme.spaceMedium
    border.color: theme.border
    data: [ColumnLayout {
        id: layout
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: theme.spaceMedium
        spacing: theme.spaceSmall
        RowLayout {
            Layout.fillWidth: true
            visible: card.title.length > 0
            LineIcon {
                kind: card.glyph
                ink: theme.textSecondary
                Layout.preferredHeight: 18; Layout.preferredWidth: 18
            }
            Text {
                Layout.fillWidth: true
                text: card.title; textFormat: Text.PlainText
                wrapMode: Text.Wrap
                font.pixelSize: 15; font.weight: Font.DemiBold; color: theme.text
            }
            ActionButton {
                objectName: "copyOperationCard"
                visible: card.copyDetails.length > 0
                text: "Kopyala"
                quiet: true
                onClicked: backend.copyOperationText([card.title, card.stage, card.copyDetails].filter(Boolean).join("\n"))
            }
        }
        StatusBadge { Layout.fillWidth: true; visible: card.stage.length > 0; text: card.stage }
        ColumnLayout { id: details; Layout.fillWidth: true; spacing: 6 }
    }]
}

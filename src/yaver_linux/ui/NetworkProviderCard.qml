import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SurfaceCard {
    id: card
    Theme { id: theme }
    property string title
    property string cardId
    property bool expanded: false
    default property alias details: pane.data

    implicitHeight: panel.implicitHeight + 18
    radius: 12
    color: theme.surfaceAlt
    border.color: theme.border

    children: [ColumnLayout {
        id: panel
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: 9
        spacing: 6

        ActionButton {
            objectName: card.cardId
            Layout.fillWidth: true
            text: card.title
            glyph: card.expanded ? "down" : "right"
            selected: card.expanded
            Accessible.expanded: card.expanded
            Accessible.name: card.title
            Accessible.description: card.expanded ? "Ayrıntıları kapat" : "Ayrıntıları aç"
            onClicked: card.expanded = !card.expanded
        }
        ColumnLayout {
            id: pane
            Layout.fillWidth: true
            visible: card.expanded
        }
    }]
}

import QtQuick
import QtQuick.Layouts

// Shared Muhafız-standard KPI / summary counter card.
SurfaceCard {
    id: tile
    Theme { id: theme }
    property string label: ""
    property string value: "0"
    property string glyph: "info"
    property color toneColor: theme.accent
    property bool active: false
    signal clicked()

    Accessible.role: Accessible.Button
    Accessible.name: tile.label + ": " + tile.value
    Accessible.onPressAction: tile.clicked()

    Layout.fillWidth: true
    Layout.preferredWidth: 1
    implicitHeight: 76
    radius: 14
    color: tile.active ? theme.selectedBg : (mouse.containsMouse ? theme.raised : theme.surface)
    border.color: tile.active ? theme.accent : (mouse.containsMouse ? theme.borderStrong : theme.border)

    RowLayout {
        anchors { fill: parent; margins: 14 }
        spacing: 12

        Rectangle {
            width: 38; height: 38; radius: 11
            color: Qt.rgba(tile.toneColor.r, tile.toneColor.g, tile.toneColor.b, 0.14)
            border.width: 1
            border.color: Qt.rgba(tile.toneColor.r, tile.toneColor.g, tile.toneColor.b, 0.34)
            LineIcon {
                anchors.centerIn: parent
                width: 18; height: 18
                kind: tile.glyph
                ink: tile.toneColor
            }
        }

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 2
            Text {
                Layout.fillWidth: true
                text: tile.value
                color: theme.text
                font.pixelSize: 22
                font.weight: Font.DemiBold
                elide: Text.ElideRight
                textFormat: Text.PlainText
            }
            Text {
                Layout.fillWidth: true
                text: tile.label
                color: theme.muted
                font.pixelSize: 12
                elide: Text.ElideRight
                textFormat: Text.PlainText
            }
        }
    }

    ClickArea {
        id: mouse
        onClicked: tile.clicked()
    }
}

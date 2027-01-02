import QtQuick
import QtQuick.Layouts

// The areas Yaver works in. The ones the current request really touches light up, the others step back.
RowLayout {
    id: topics
    property var lit: []
    property bool engaged: false
    property bool narrow: false
    signal picked(string key)
    spacing: narrow ? 6 : 12

    Repeater {
        model: [
            { key: "system", label: "Sistem", glyph: "gauge" },
            { key: "security", label: "Güvenlik", glyph: "shield" },
            { key: "web", label: "İnternet", glyph: "globe" },
            { key: "desktop", label: "Masaüstü", glyph: "screen" },
            { key: "files", label: "Dosyalar", glyph: "file" }
        ]
        delegate: Rectangle {
            id: tile
            required property var modelData
            readonly property bool on: (topics.lit || []).indexOf(modelData.key) >= 0
            objectName: "stageTopic_" + modelData.key
            Accessible.role: Accessible.Button
            Accessible.name: modelData.label
            Accessible.onPressAction: topics.picked(modelData.key)
            Layout.fillWidth: true
            Layout.maximumWidth: 150
            implicitHeight: topics.narrow ? 40 : 62
            radius: 12
            color: on ? Qt.rgba(SharedTheme.stageAccent.r, SharedTheme.stageAccent.g, SharedTheme.stageAccent.b, 0.10)
                : area.containsMouse ? SharedTheme.stageButtonQuiet : "transparent"
            border.width: 1
            border.color: on ? SharedTheme.stageAccent : Qt.rgba(1, 1, 1, 0.07)
            opacity: topics.engaged && !on && !area.containsMouse ? 0.45 : 1
            Behavior on opacity { NumberAnimation { duration: SharedTheme.motion * 2 } }
            Behavior on border.color { ColorAnimation { duration: SharedTheme.motion * 2 } }
            Behavior on color { ColorAnimation { duration: SharedTheme.motion * 2 } }

            // The light under the tile that is on.
            Rectangle {
                anchors { left: parent.left; right: parent.right; bottom: parent.bottom; leftMargin: 14; rightMargin: 14 }
                height: 2; radius: 1
                color: SharedTheme.stageAccent
                opacity: tile.on ? 1 : 0
                Behavior on opacity { NumberAnimation { duration: SharedTheme.motion * 2 } }
            }
            GridLayout {
                anchors.centerIn: parent
                columns: topics.narrow ? 2 : 1
                columnSpacing: 6; rowSpacing: 5
                LineIcon {
                    Layout.alignment: Qt.AlignCenter
                    Layout.preferredWidth: 18; Layout.preferredHeight: 18
                    kind: tile.modelData.glyph
                    ink: tile.on ? SharedTheme.stageAccent : SharedTheme.stageMuted
                }
                Text {
                    Layout.alignment: Qt.AlignCenter
                    visible: !topics.narrow || tile.width > 84
                    text: tile.modelData.label
                    color: tile.on ? SharedTheme.stageText : SharedTheme.stageMuted
                    font.pixelSize: topics.narrow ? 12 : 13
                    font.weight: tile.on ? Font.DemiBold : Font.Medium
                }
            }
            ClickArea { id: area; onClicked: topics.picked(tile.modelData.key) }
        }
    }
}

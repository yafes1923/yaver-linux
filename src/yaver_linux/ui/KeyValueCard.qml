import QtQuick
import QtQuick.Layouts

// Shared Muhafız-standard structured key-value card with icon header and aligned rows.
SurfaceCard {
    id: kvCard
    Theme { id: theme }
    property string title: ""
    property string glyph: "info"
    property color iconColor: theme.accent
    // Array of { label: string, value: string, highlight?: bool }
    property var rows: []

    Layout.fillWidth: true
    Layout.fillHeight: true
    Layout.preferredWidth: 1
    implicitHeight: bodyCol.implicitHeight + 32
    radius: theme.radiusCard

    ColumnLayout {
        id: bodyCol
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
        spacing: 12

        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Rectangle {
                width: 34; height: 34; radius: 10
                color: Qt.rgba(kvCard.iconColor.r, kvCard.iconColor.g, kvCard.iconColor.b, 0.14)
                border.width: 1
                border.color: Qt.rgba(kvCard.iconColor.r, kvCard.iconColor.g, kvCard.iconColor.b, 0.34)
                LineIcon {
                    anchors.centerIn: parent
                    width: 17; height: 17
                    kind: kvCard.glyph
                    ink: kvCard.iconColor
                }
            }
            Text {
                Layout.fillWidth: true
                text: kvCard.title
                color: theme.text
                font.pixelSize: 14
                font.weight: Font.DemiBold
                elide: Text.ElideRight
                textFormat: Text.PlainText
            }
        }

        Rectangle {
            Layout.fillWidth: true
            height: 1
            color: theme.borderSubtle
        }

        ColumnLayout {
            Layout.fillWidth: true
            spacing: 8
            Repeater {
                model: kvCard.rows || []
                delegate: RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    spacing: 12
                    Text {
                        Layout.preferredWidth: Math.min(160, kvCard.width * 0.42)
                        text: String(modelData.label || "")
                        color: theme.muted
                        font.pixelSize: 12
                        wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
                    }
                    Text {
                        Layout.fillWidth: true
                        horizontalAlignment: Text.AlignRight
                        text: String(modelData.value || "Ölçülemiyor")
                        color: modelData.highlight ? theme.accent : theme.text
                        font.pixelSize: 12
                        font.weight: modelData.highlight ? Font.DemiBold : Font.Medium
                        wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
                    }
                }
            }
        }
    }
}

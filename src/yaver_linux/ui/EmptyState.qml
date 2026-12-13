import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: placeholder
    Theme { id: theme }
    property string text: ""
    property string glyph: "logs"
    spacing: theme.spaceSmall
    LineIcon { Layout.alignment: Qt.AlignHCenter; kind: placeholder.glyph; ink: theme.muted }
    Text {
        Layout.fillWidth: true
        text: placeholder.text; textFormat: Text.PlainText
        horizontalAlignment: Text.AlignHCenter; wrapMode: Text.Wrap
        color: theme.textSecondary; font.pixelSize: theme.fontBody
    }
}

import QtQuick
import QtQuick.Layouts

SurfaceCard {
    Theme { id: theme }
    property string title: ""
    property string body: ""
    implicitHeight: details.implicitHeight + 36
    ColumnLayout {
        id: details; anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 18; spacing: 12
        Text { text: title; textFormat: Text.PlainText; color: theme.accent; font.pixelSize: 16; font.weight: Font.DemiBold }
        Text { Layout.fillWidth: true; text: body; textFormat: Text.PlainText; wrapMode: Text.WrapAnywhere; color: theme.textSecondary; font.pixelSize: 13; lineHeight: 1.4 }
    }
}

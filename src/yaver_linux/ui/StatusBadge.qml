import QtQuick
import QtQuick.Layouts

RowLayout {
    id: badge
    property string text: ""
    property string tone: ""
    readonly property color ink: tone === "cancelled" ? theme.muted : tone === "success" ? theme.success
        : tone === "error" ? theme.danger
        : tone === "warning" ? theme.warning
        : tone === "info" || tone === "running" || tone === "pending" ? theme.info : theme.textSecondary
    Theme { id: theme }
    spacing: 6
    LineIcon {
        Layout.preferredWidth: 15; Layout.preferredHeight: 15
        kind: badge.tone === "cancelled" ? "close"
            : badge.tone === "success" ? "check" : badge.tone === "root" ? "shield"
            : badge.tone === "error" || badge.tone === "warning" ? "alert" : "clock"
        ink: badge.ink
    }
    Text {
        Layout.fillWidth: true
        text: badge.text
        color: badge.ink
        textFormat: Text.PlainText
        wrapMode: Text.Wrap
        font.pixelSize: theme.fontSmall
    }
}

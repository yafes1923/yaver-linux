import QtQuick
import QtQuick.Controls

ToolTip {
    id: tip
    Theme { id: theme }
    delay: 450
    timeout: 5000
    padding: theme.spaceSmall
    width: Math.min(320, implicitWidth)
    contentItem: Text {
        text: tip.text
        color: theme.text
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        font.pixelSize: theme.fontSmall
    }
    background: Rectangle {
        color: theme.raised
        radius: theme.radiusControl
        border.color: theme.border
    }
}

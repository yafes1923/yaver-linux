import QtQuick
import QtQuick.Controls

TextArea {
    id: field
    Theme { id: theme }
    selectByMouse: true
    color: theme.text
    placeholderTextColor: theme.muted
    font.pixelSize: theme.fontBody
    padding: theme.spaceSmall
    background: Rectangle {
        radius: theme.radiusControl
        color: theme.inputBg
        border.color: field.activeFocus ? theme.accent : theme.border
        border.width: field.activeFocus ? 1.5 : 1
    }
}

import QtQuick
import QtQuick.Controls

TextField {
    id: field
    Theme { id: theme }
    readonly property color fieldAccent: theme.accent
    readonly property color fieldMuted: theme.muted
    implicitHeight: theme.controlHeight
    hoverEnabled: true
    leftPadding: 10
    color: theme.text
    placeholderTextColor: theme.muted
    selectByMouse: true
    font.pixelSize: 13
    background: Rectangle {
        antialiasing: true
        radius: theme.radiusControl; color: field.enabled ? theme.inputBg : theme.buttonDisabled
        border.color: field.activeFocus ? theme.accent : field.hovered ? theme.borderStrong : theme.border
        border.width: field.activeFocus ? 1.5 : 1
    }
}

import QtQuick
import QtQuick.Controls

TextField {
    id: field
    readonly property color fieldAccent: SharedTheme.accent
    readonly property color fieldMuted: SharedTheme.muted
    implicitHeight: SharedTheme.controlHeight
    hoverEnabled: true
    leftPadding: 10
    color: SharedTheme.text
    placeholderTextColor: SharedTheme.muted
    selectByMouse: true
    font.pixelSize: 13
    background: Rectangle {
        antialiasing: true
        radius: SharedTheme.radiusControl; color: field.enabled ? SharedTheme.inputBg : SharedTheme.buttonDisabled
        border.color: field.activeFocus ? SharedTheme.accent : field.hovered ? SharedTheme.borderStrong : SharedTheme.border
        border.width: field.activeFocus ? 1.5 : 1
    }
}

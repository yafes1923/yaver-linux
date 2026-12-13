import QtQuick
import QtQuick.Controls

Slider {
    id: control
    Theme { id: theme }
    implicitHeight: 34
    focusPolicy: Qt.StrongFocus
    background: Rectangle {
        x: control.leftPadding
        y: (control.height - height) / 2
        width: control.availableWidth; height: 5; radius: 3
        color: theme.border
        Rectangle { width: control.visualPosition * parent.width; height: parent.height; radius: parent.radius; color: theme.accentBorder }
    }
    handle: Rectangle {
        x: control.leftPadding + control.visualPosition * (control.availableWidth - width)
        y: (control.height - height) / 2
        width: 17; height: 17; radius: 9
        color: control.enabled ? (control.pressed ? theme.accentSoft : theme.accent) : theme.muted
        border.width: control.activeFocus ? 2 : 1
        border.color: control.activeFocus ? theme.text : theme.borderStrong
    }
}

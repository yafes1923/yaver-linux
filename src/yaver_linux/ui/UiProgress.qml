import QtQuick
import QtQuick.Controls

ProgressBar {
    id: control
    Theme { id: theme }
    implicitHeight: 7
    background: Rectangle {
        radius: 4; color: theme.inputBg; border.color: theme.border
    }
    contentItem: Item {
        clip: true
        Rectangle {
            id: fill
            width: (control.indeterminate ? 0.24 : control.visualPosition) * parent.width
            height: parent.height
            radius: 4; color: theme.accent
            NumberAnimation on x {
                from: 0; to: Math.max(0, control.width * 0.76)
                duration: 1100; loops: Animation.Infinite
                running: control.visible && control.indeterminate && theme.motion > 0
                onStopped: fill.x = 0
            }
        }
    }
}

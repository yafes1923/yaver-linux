import QtQuick
import QtQuick.Controls

BusyIndicator {
    id: control
    Theme { id: theme }
    implicitWidth: 22; implicitHeight: 22
    contentItem: Item {
        LineIcon {
            anchors.centerIn: parent
            width: Math.min(parent.width, 20); height: width
            kind: "clock"; ink: theme.accent
            RotationAnimator on rotation {
                from: 0; to: 360; duration: 1300; loops: Animation.Infinite
                running: control.visible && control.running && theme.motion > 0
            }
        }
    }
}

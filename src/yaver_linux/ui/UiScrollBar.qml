import QtQuick
import QtQuick.Controls

ScrollBar {
    id: bar
    Theme { id: theme }
    padding: 2
    minimumSize: 0.07
    contentItem: Rectangle {
        implicitWidth: 6
        implicitHeight: 6
        radius: 3
        color: bar.pressed ? theme.accent : bar.hovered ? theme.muted : theme.borderStrong
        opacity: bar.size < 1 && bar.policy !== ScrollBar.AlwaysOff ? 1 : 0
    }
}

import QtQuick

Rectangle {
    id: mark
    Theme { id: theme }
    property bool checked: false
    property bool focused: false
    property bool hovered: false
    property bool toggle: false
    implicitWidth: toggle ? 36 : 18
    implicitHeight: 18
    radius: toggle ? 9 : 4
    color: checked ? theme.selectedBg : hovered ? theme.buttonHover : theme.inputBg
    border.width: focused ? 2 : 1
    border.color: focused || checked ? theme.accent : theme.borderStrong
    LineIcon {
        visible: !mark.toggle && mark.checked
        anchors.centerIn: parent
        width: 14; height: 14; kind: "check"; ink: theme.accent
    }
    Rectangle {
        visible: mark.toggle
        x: mark.checked ? parent.width - width - 4 : 4
        anchors.verticalCenter: parent.verticalCenter
        width: 10; height: 10; radius: 5
        color: mark.checked ? theme.accent : theme.muted
        Behavior on x { NumberAnimation { duration: theme.motion } }
    }
}

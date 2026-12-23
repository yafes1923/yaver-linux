import QtQuick

Rectangle {
    id: mark
    property bool checked: false
    property bool focused: false
    property bool hovered: false
    property bool toggle: false
    implicitWidth: toggle ? 36 : 18
    implicitHeight: 18
    radius: toggle ? 9 : 4
    color: checked ? SharedTheme.selectedBg : hovered ? SharedTheme.buttonHover : SharedTheme.inputBg
    border.width: focused ? 2 : 1
    border.color: focused || checked ? SharedTheme.accent : SharedTheme.borderStrong
    LineIcon {
        visible: !mark.toggle && mark.checked
        anchors.centerIn: parent
        width: 14; height: 14; kind: "check"; ink: SharedTheme.accent
    }
    Rectangle {
        visible: mark.toggle
        x: mark.checked ? parent.width - width - 4 : 4
        anchors.verticalCenter: parent.verticalCenter
        width: 10; height: 10; radius: 5
        color: mark.checked ? SharedTheme.accent : SharedTheme.muted
        Behavior on x { NumberAnimation { duration: SharedTheme.motion } }
    }
}

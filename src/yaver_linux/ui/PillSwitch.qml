import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Shared Muhafız-standard compact pill toggle switch (right-aligned, never clips or bleeds cyan when OFF).
Switch {
    id: control
    Theme { id: theme }
    Layout.alignment: Qt.AlignVCenter
    Layout.preferredWidth: 52
    Layout.preferredHeight: 32
    implicitWidth: 52
    implicitHeight: 32
    padding: 4
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus

    indicator: Rectangle {
        width: 44
        height: 24
        radius: 12
        anchors.centerIn: parent
        color: control.checked
            ? Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.22)
            : (control.hovered ? theme.buttonHover : theme.background)
        border.width: control.activeFocus ? 2 : 1
        border.color: control.checked
            ? theme.accent
            : (control.activeFocus ? theme.textSecondary : theme.borderStrong)
        opacity: control.enabled ? 1 : 0.45
        Behavior on color { ColorAnimation { duration: theme.motion } }
        Rectangle {
            x: control.checked ? parent.width - width - 4 : 4
            anchors.verticalCenter: parent.verticalCenter
            width: 16
            height: 16
            radius: 8
            color: control.checked ? theme.accent : theme.muted
            Behavior on x { NumberAnimation { duration: theme.motion } }
        }
    }
    contentItem: Item {}
}

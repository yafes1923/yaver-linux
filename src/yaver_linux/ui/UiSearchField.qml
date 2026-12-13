import QtQuick

SettingInput {
    id: field
    Theme { id: searchTheme }
    leftPadding: 34
    background: Rectangle {
        antialiasing: true
        radius: searchTheme.radiusControl
        color: field.enabled ? searchTheme.inputBg : searchTheme.buttonDisabled
        border.color: field.activeFocus ? searchTheme.accent : field.hovered ? searchTheme.borderStrong : searchTheme.border
        border.width: field.activeFocus ? 1.5 : 1
    }
    LineIcon {
        x: 10; anchors.verticalCenter: parent.verticalCenter
        width: 16; height: 16; kind: "search"; ink: field.activeFocus ? searchTheme.accent : searchTheme.muted
    }
}

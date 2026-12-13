import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

CheckBox {
    id: control
    Theme { id: theme }
    Layout.fillWidth: true
    spacing: 9
    padding: 3
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    implicitHeight: Math.max(30, implicitContentHeight + topPadding + bottomPadding)
    indicator: UiChoiceIndicator {
        x: control.leftPadding; anchors.verticalCenter: parent.verticalCenter
        toggle: false
        checked: control.checked
        focused: control.activeFocus
        hovered: control.hovered
        opacity: control.enabled ? 1 : 0.45
    }
    contentItem: Text {
        leftPadding: control.indicator.width + control.spacing
        text: control.text
        wrapMode: Text.Wrap
        textFormat: Text.PlainText
        verticalAlignment: Text.AlignVCenter
        color: control.enabled ? theme.textSecondary : theme.subtle
        font.pixelSize: theme.fontBody
    }
}

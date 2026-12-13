import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Button {
    id: control
    Theme { id: theme }
    property string glyph: ""
    property bool selected: false
    property bool dot: false
    property int badgeCount: 0
    property int iconSize: 18
    property int textSize: theme.fontBody
    readonly property int selectionBorderWidth: visualFocus ? 1 : 0
    padding: 10
    leftPadding: 14
    rightPadding: 12
    implicitHeight: Math.max(40, implicitContentHeight + topPadding + bottomPadding)
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    Accessible.name: text
    Accessible.selected: selected
    contentItem: RowLayout {
        spacing: 11
        LineIcon {
            Layout.preferredWidth: control.iconSize; Layout.preferredHeight: control.iconSize
            kind: control.glyph; ink: control.selected ? theme.accent : theme.muted
        }
        Text {
            Layout.fillWidth: true
            text: control.text
            textFormat: Text.PlainText
            maximumLineCount: 1
            elide: Text.ElideRight
            fontSizeMode: Text.HorizontalFit
            minimumPixelSize: Math.max(10, control.textSize - 2)
            color: control.selected ? theme.text : theme.textSecondary
            font.pixelSize: control.textSize
            font.weight: control.selected ? Font.DemiBold : Font.Normal
        }
        Rectangle {
            visible: control.badgeCount > 0
            implicitWidth: Math.max(20, badgeLbl.implicitWidth + 10)
            implicitHeight: 18
            radius: 9
            color: Qt.rgba(theme.warning.r, theme.warning.g, theme.warning.b, 0.2)
            border.width: 1
            border.color: Qt.rgba(theme.warning.r, theme.warning.g, theme.warning.b, 0.55)
            Text {
                id: badgeLbl
                anchors.centerIn: parent
                text: String(control.badgeCount)
                color: theme.warning
                font.pixelSize: 10
                font.weight: Font.DemiBold
            }
        }
        Rectangle { visible: control.dot && control.badgeCount === 0; implicitWidth: 4; implicitHeight: 4; radius: 2; color: theme.muted }
    }
    background: Rectangle {
        radius: theme.radiusControl
        color: control.selected ? theme.selectedBg : control.hovered ? theme.buttonHover : "transparent"
        border.width: control.visualFocus ? 1 : 0
        border.color: control.visualFocus ? theme.accentBorder : "transparent"
        Rectangle {
            visible: control.selected
            width: 3; height: Math.min(24, Math.max(18, parent.height - 20)); radius: 2
            anchors.left: parent.left; anchors.leftMargin: 3
            anchors.verticalCenter: parent.verticalCenter
            color: theme.accent
        }
        Behavior on color { ColorAnimation { duration: theme.motion } }
    }
}

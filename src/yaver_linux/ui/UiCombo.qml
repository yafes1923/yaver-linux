import QtQuick
import QtQuick.Controls

ComboBox {
    id: control
    property string leadingGlyph: ""
    property string label: ""   // what is being chosen, for screen readers and Computer Use
    property color emphasis: SharedTheme.accent
    property bool emphasized: false
    implicitWidth: Math.max(132, Math.min(340, implicitContentWidth + leftPadding + rightPadding))
    implicitHeight: SharedTheme.controlHeight
    hoverEnabled: true
    focusPolicy: Qt.StrongFocus
    leftPadding: leadingGlyph ? 31 : 12
    rightPadding: 29
    Accessible.name: label ? label + ": " + displayText : displayText
    Accessible.onPressAction: {
        if (!control.enabled) return
        if (control.popup.visible) control.popup.close()
        else control.popup.open()
    }
    background: Rectangle {
        color: !control.enabled ? SharedTheme.buttonDisabled : control.hovered || control.popup.visible ? SharedTheme.buttonHover : SharedTheme.inputBg
        radius: SharedTheme.radiusControl
        border.width: control.activeFocus ? 1.5 : 1
        border.color: control.activeFocus ? SharedTheme.accent : control.emphasized ? control.emphasis : SharedTheme.border
    }
    LineIcon {
        objectName: "modeSymbol"
        visible: control.leadingGlyph !== ""
        kind: control.leadingGlyph
        ink: control.emphasis
        x: 10; anchors.verticalCenter: parent.verticalCenter
        width: 16; height: 16
    }
    indicator: LineIcon {
        x: control.width - width - 8
        anchors.verticalCenter: parent.verticalCenter
        width: 16; height: 16
        kind: "down"
        ink: control.enabled ? SharedTheme.textSecondary : SharedTheme.subtle
    }
    contentItem: Text {
        text: control.displayText
        textFormat: Text.PlainText
        font.pixelSize: SharedTheme.fontBody
        color: control.enabled ? SharedTheme.text : SharedTheme.subtle
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideRight
    }
    delegate: ItemDelegate {
        id: option
        required property int index
        width: ListView.view ? ListView.view.width : control.width
        highlighted: control.highlightedIndex === index
        hoverEnabled: true
        padding: 8
        implicitHeight: Math.max(36, implicitContentHeight + topPadding + bottomPadding)
        text: control.textAt(index)
        Accessible.name: text
        Accessible.onPressAction: {
            control.currentIndex = option.index
            control.activated(option.index)
            control.popup.close()
        }
        contentItem: Text {
            text: option.text
            textFormat: Text.PlainText
            wrapMode: Text.Wrap
            color: SharedTheme.text
            font.pixelSize: SharedTheme.fontBody
            font.weight: control.currentIndex === option.index ? Font.DemiBold : Font.Normal
            leftPadding: 4
            rightPadding: 22
        }
        LineIcon {
            visible: control.currentIndex === option.index
            anchors.right: parent.right; anchors.rightMargin: 8
            anchors.verticalCenter: parent.verticalCenter
            width: 15; height: 15; kind: "check"; ink: control.emphasis
        }
        background: Rectangle {
            radius: SharedTheme.radiusControl - 2
            color: option.highlighted || option.hovered ? SharedTheme.buttonHover
                : control.currentIndex === option.index ? SharedTheme.selectedBg : "transparent"
        }
    }
    popup: Popup {
        y: control.height + 4
        width: control.width
        height: Math.min(implicitHeight, 320)
        implicitHeight: list.contentHeight + topPadding + bottomPadding
        padding: 4
        margins: 6
        background: Rectangle { radius: SharedTheme.radiusControl; color: SharedTheme.surface; border.color: SharedTheme.borderStrong }
        contentItem: ListView {
            id: list
            clip: true
            model: control.popup.visible ? control.delegateModel : null
            currentIndex: control.highlightedIndex
            ScrollBar.vertical: UiScrollBar {}
        }
    }
}

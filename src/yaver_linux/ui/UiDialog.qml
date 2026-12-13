import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Dialog {
    id: dialog
    Theme { id: theme }
    property string glyph: "alert"
    property string tone: ""
    property bool hasActions: false
    property bool destructive: false
    property string confirmText: "Onayla"
    property int preferredWidth: 510
    readonly property bool privileged: tone === "root"
    width: Math.min(preferredWidth, parent ? parent.width - 32 : preferredWidth)
    modal: true
    focus: true
    padding: 16
    closePolicy: Popup.CloseOnEscape
    header: RowLayout {
        spacing: 8
        LineIcon {
            Layout.leftMargin: 16; Layout.topMargin: 10; Layout.bottomMargin: 4
            Layout.preferredWidth: 20; Layout.preferredHeight: 20
            kind: dialog.glyph; ink: dialog.tone === "warning" ? theme.warning : dialog.tone === "error" ? theme.danger : theme.textSecondary
        }
        Text {
            Layout.fillWidth: true; Layout.topMargin: 10; Layout.bottomMargin: 4
            text: dialog.title; wrapMode: Text.Wrap; textFormat: Text.PlainText
            color: theme.text; font.pixelSize: theme.fontTitle; font.weight: Font.DemiBold
        }
        IconButton {
            visible: dialog.closePolicy !== Popup.NoAutoClose
            Layout.rightMargin: 12; Layout.topMargin: 10
            glyph: "close"; hint: "Pencereyi kapat"
            onClicked: dialog.reject()
        }
    }
    footer: UiDialogActions {
        visible: dialog.hasActions
        ActionButton { text: "Vazgeç"; DialogButtonBox.buttonRole: DialogButtonBox.RejectRole }
        ActionButton { text: dialog.confirmText; primary: true; consent: true; tone: dialog.destructive ? "danger" : dialog.tone; DialogButtonBox.buttonRole: DialogButtonBox.AcceptRole }
    }
    background: Rectangle {
        radius: theme.radius; color: theme.surface
        border.color: theme.borderStrong
    }
    Overlay.modal: Rectangle { color: theme.overlay }
    enter: Transition { NumberAnimation { property: "opacity"; from: 0; to: 1; duration: theme.motion } }
}

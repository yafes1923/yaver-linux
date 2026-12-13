import QtQuick
import QtQuick.Layouts

SurfaceCard {
    id: notice
    Theme { id: theme }
    property string text: ""
    property string tone: "warning"
    property bool dismissible: false
    property bool copyable: false
    signal dismissed()
    implicitHeight: row.implicitHeight + 16
    color: tone === "error" ? theme.dangerBg : theme.surfaceAlt
    border.color: tone === "error" ? theme.dangerBorder : theme.border
    RowLayout {
        id: row
        anchors.left: parent.left; anchors.right: parent.right
        anchors.verticalCenter: parent.verticalCenter
        anchors.margins: 8
        StatusBadge { Layout.fillWidth: true; text: notice.text; tone: notice.tone }
        ActionButton { objectName: "copyNotice"; visible: notice.copyable; text: "Kopyala"; quiet: true; onClicked: backend.copyOperationText(notice.text) }
        IconButton { visible: notice.dismissible; glyph: "close"; hint: "Bildirimi kapat"; onClicked: notice.dismissed() }
    }
}

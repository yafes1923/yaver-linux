import QtQuick
import QtQuick.Layouts

// One short fact of an answer. The bar is there only when the value itself names one percentage.
Rectangle {
    id: tile
    property var info: ({})
    readonly property string tone: String((info && info.tone) || "")
    readonly property color ink: tone === "danger" ? SharedTheme.danger : tone === "warning" ? SharedTheme.warning
        : tone === "success" ? SharedTheme.success : SharedTheme.stageAccent
    property bool large: false  // the same for a whole group, so its values stand in one size
    readonly property real ratio: info && info.ratio !== undefined ? Number(info.ratio) : -1
    readonly property string title: String((info && info.title) || "")
    readonly property string value: String((info && info.value) || "")
    readonly property string number: String((info && info.number) || "")

    // As in the chat: pictures and HTML of the answer are taken out, so a tile never asks a server for anything.
    function safe(part) { return part.length > 0 ? backend.messageHtml(part, false, [], true).replace(/margin-bottom:9px/g, "margin-bottom:0") : "" }

    objectName: "stageTile"
    implicitHeight: column.implicitHeight + 28
    radius: 14
    color: tone === "danger" || tone === "warning" || tone === "success" ? Qt.tint(SharedTheme.stageCard, Qt.rgba(ink.r, ink.g, ink.b, 0.07)) : SharedTheme.stageCard
    border.color: tone === "danger" || tone === "warning" || tone === "success" ? Qt.rgba(ink.r, ink.g, ink.b, 0.55) : Qt.rgba(1, 1, 1, 0.08)

    ColumnLayout {
        id: column
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
        spacing: 7
        RowLayout {
            visible: tile.title.length > 0 || tile.number.length > 0
            Layout.fillWidth: true
            spacing: 8
            Text {
                visible: tile.number.length > 0
                text: tile.number
                textFormat: Text.PlainText
                color: tile.ink
                font.pixelSize: 15; font.weight: Font.DemiBold
            }
            Rectangle {
                visible: tile.number.length === 0 && (tile.tone === "danger" || tile.tone === "warning" || tile.tone === "success")
                Layout.preferredWidth: 8; Layout.preferredHeight: 8
                radius: 4; color: tile.ink
            }
            Text {
                Layout.fillWidth: true
                visible: tile.title.length > 0
                text: tile.safe(tile.title)
                textFormat: Text.RichText
                color: tile.value.length > 0 ? SharedTheme.stageMuted : SharedTheme.stageText
                font.pixelSize: 13; font.weight: Font.Medium
                wrapMode: Text.WordWrap
            }
        }
        Text {
            objectName: "stageTileValue"
            visible: tile.value.length > 0
            Layout.fillWidth: true
            text: tile.safe(tile.value)
            textFormat: Text.RichText
            color: SharedTheme.stageText
            linkColor: SharedTheme.stageAccent
            font.pixelSize: tile.large ? 18 : 15
            font.weight: tile.large ? Font.DemiBold : Font.Normal
            wrapMode: Text.WrapAtWordBoundaryOrAnywhere
            onLinkActivated: link => backend.openSource(link)
        }
        Rectangle {
            objectName: "stageTileBar"
            visible: tile.ratio >= 0
            Layout.fillWidth: true
            implicitHeight: 5; radius: 2.5
            color: Qt.rgba(1, 1, 1, 0.08)
            Rectangle {
                height: parent.height; radius: parent.radius
                color: tile.ink
                property real grown: SharedTheme.motion > 0 ? 0 : 1
                width: parent.width * Math.max(0, Math.min(1, tile.ratio)) * grown
                NumberAnimation on grown { running: SharedTheme.motion > 0; to: 1; duration: 800; easing.type: Easing.OutCubic }
            }
        }
        Text {
            visible: text.length > 0
            Layout.fillWidth: true
            text: String((tile.info && tile.info.detail) || "")
            textFormat: Text.PlainText
            color: SharedTheme.stageMuted
            font.pixelSize: 12
            wrapMode: Text.WordWrap
        }
    }
}

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SurfaceCard {
    id: card
    Theme { id: theme }
    objectName: "diskUsageCard"
    property var diskData: ({})
    property bool expanded: false
    Layout.fillWidth: true
    implicitHeight: content.implicitHeight + 32
    radius: 12; color: theme.surfaceAlt; border.color: theme.border
    ColumnLayout {
        id: content
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 16; spacing: 10
        RowLayout {
            Layout.fillWidth: true
            Text {
                objectName: "diskHeaderText"
                Layout.fillWidth: true
                text: (card.diskData.title || "Depolama") + " · " + (card.diskData.type || "Türü ölçülemiyor") + (card.diskData.model && card.diskData.model !== "Ölçülemiyor" ? " · " + card.diskData.model : "")
                color: theme.text; font.pixelSize: 17; textFormat: Text.PlainText; elide: Text.ElideRight
            }
            Text { objectName: "diskPercent"; text: "%" + Number(card.diskData.percent || 0).toFixed(1); color: theme.accent; font.pixelSize: 20 }
        }
        UiProgress {
            objectName: "diskUsageProgress"
            Layout.fillWidth: true; from: 0; to: 100; value: Math.max(0,Math.min(100,Number(card.diskData.percent || 0)))
            background: Rectangle { implicitHeight: 8; color: theme.raised; radius: 4 }
            contentItem: Item { implicitHeight: 8; Rectangle { width: parent.width * parent.parent.visualPosition; height: parent.height; radius: 4; color: theme.accent } }
        }
        Text {
            objectName: "diskCapacityText"
            Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.textSecondary; font.pixelSize: 14
            text: "Toplam " + Number(card.diskData.totalGiB || 0).toFixed(1) + " GiB  ·  Kullanılan " + Number(card.diskData.usedGiB || 0).toFixed(1) + " GiB  ·  Boş " + Number(card.diskData.freeGiB || 0).toFixed(1) + " GiB"
        }
        ActionButton { objectName: "toggleDiskDetails"; text: card.expanded ? "Ayrıntıları gizle" : "Ayrıntıları göster"; quiet: true; implicitHeight: 30; onClicked: card.expanded = !card.expanded }
        Text {
            objectName: "diskMountDetails"
            Layout.fillWidth: true; visible: card.expanded; wrapMode: Text.WordWrap; textFormat: Text.PlainText; color: theme.muted; font.pixelSize: 12
            text: "Model: " + (card.diskData.model || "Ölçülemiyor") + "\nTür: " + (card.diskData.type || "Türü ölçülemiyor") + "\nDosya sistemi: " + (card.diskData.fstype || "Bilinmiyor") + "\nBağlama noktaları: " + (card.diskData.mountpoints || []).join(", ") + "\nAygıt: " + (card.diskData.devices || []).join(", ")
        }
    }
}

import QtQuick
import QtQuick.Layouts

// Modern Avast-Style Clickable Subsystem Card (Graphical LineIcon, zero abbreviation boxes)
// Part of HealthSecurityPage; "root" and "theme" are that page's.
Rectangle {
    id: tile
    required property var cardData
    readonly property bool selected: root.selectedCardId === String(cardData.id || "")
    readonly property color stColor: root.statusColor(cardData.status)
    objectName: "guardianCard_" + (cardData.id || "")
    Layout.fillWidth: true
    implicitHeight: 142
    radius: 16
    color: tile.selected ? theme.selectedBg : (tileHover.containsMouse ? theme.raised : theme.surface)
    border.width: tile.selected ? 1.5 : 1
    border.color: tile.selected ? theme.accent : (cardData.status === "critical" ? theme.dangerBorder : (tileHover.containsMouse ? theme.borderStrong : theme.border))

    Accessible.role: Accessible.Button
    Accessible.name: (cardData.title || "") + " — " + (cardData.status_tr || "") + " — " + (cardData.headline || "")
    Accessible.onPressAction: root.openCardDetail(cardData.id)

    Behavior on color { ColorAnimation { duration: theme.motion } }
    Behavior on border.color { ColorAnimation { duration: theme.motion } }

    RowLayout {
        anchors { fill: parent; margins: 16 }
        spacing: 14
        Rectangle {
            Layout.preferredWidth: 52
            Layout.preferredHeight: 70
            radius: 16
            color: Qt.alpha(tile.stColor, 0.11)
            LineIcon { anchors.centerIn: parent; width: 28; height: 28; kind: cardData.icon || "shield"; ink: tile.stColor }
        }
        ColumnLayout {
            Layout.fillWidth: true
            spacing: 6
            Text { Layout.fillWidth: true; text: cardData.title || ""; textFormat: Text.PlainText; color: theme.textSecondary; font.pixelSize: 13; elide: Text.ElideRight }
            Text { Layout.fillWidth: true; text: cardData.headline || "—"; textFormat: Text.PlainText; color: theme.text; font.pixelSize: 22; font.weight: Font.DemiBold; elide: Text.ElideRight }
            Text { Layout.fillWidth: true; text: cardData.subtitle || ""; textFormat: Text.PlainText; color: theme.muted; font.pixelSize: 12; elide: Text.ElideRight }
            RowLayout {
                Rectangle { implicitWidth: 7; implicitHeight: 7; radius: 4; color: tile.stColor }
                Text { text: cardData.status_tr || ""; textFormat: Text.PlainText; color: tile.stColor; font.pixelSize: 12 }
                Item { Layout.fillWidth: true }
                Text { text: "Ayrıntı ›"; color: theme.accent; font.pixelSize: 12 }
            }
        }
    }

    ClickArea {
        id: tileHover
        onClicked: root.openCardDetail(cardData.id)
    }
}

import QtQuick
import QtQuick.Layouts

Rectangle {
    id: card
    objectName: "infoBlockCard"
    Theme { id: theme }
    required property var cardData

    readonly property string tone: (cardData && cardData.tone) ? String(cardData.tone) : "neutral"
    readonly property color toneColor: tone === "success" ? theme.success
        : tone === "danger" ? theme.danger
        : tone === "warning" ? theme.warning
        : tone === "info" ? theme.info : theme.borderStrong

    Layout.fillWidth: true
    implicitHeight: col.implicitHeight + 22
    radius: theme.radius
    color: theme.surfaceAlt
    border.color: tone === "neutral" ? theme.border : toneColor

    // Left semantic accent stripe
    Rectangle {
        width: 3
        anchors.left: parent.left; anchors.top: parent.top; anchors.bottom: parent.bottom
        anchors.margins: 4
        radius: 2
        color: card.toneColor
    }

    ColumnLayout {
        id: col
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.leftMargin: 16; anchors.rightMargin: 12; anchors.topMargin: 11
        spacing: 8

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                Text {
                    Layout.fillWidth: true
                    text: (card.cardData && card.cardData.title) ? String(card.cardData.title) : "Özet Bilgi"
                    textFormat: Text.PlainText
                    color: theme.text
                    font.pixelSize: 14
                    font.weight: Font.DemiBold
                    wrapMode: Text.WordWrap
                }
                Text {
                    visible: !!(card.cardData && card.cardData.subtitle)
                    Layout.fillWidth: true
                    text: (card.cardData && card.cardData.subtitle) ? String(card.cardData.subtitle) : ""
                    textFormat: Text.PlainText
                    color: theme.muted
                    font.pixelSize: 11
                    wrapMode: Text.WordWrap
                }
            }
            Rectangle {
                visible: !!(card.cardData && card.cardData.badge)
                radius: 6
                color: theme.raised
                border.color: card.toneColor
                implicitWidth: badgeLbl.implicitWidth + 14
                implicitHeight: 22
                Text {
                    id: badgeLbl
                    anchors.centerIn: parent
                    text: (card.cardData && card.cardData.badge) ? String(card.cardData.badge) : ""
                    textFormat: Text.PlainText
                    color: card.tone === "neutral" ? theme.textSecondary : card.toneColor
                    font.pixelSize: 11
                    font.weight: Font.DemiBold
                }
            }
        }

        Text {
            visible: !!(card.cardData && card.cardData.summary)
            Layout.fillWidth: true
            text: (card.cardData && card.cardData.summary) ? String(card.cardData.summary) : ""
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: theme.textSecondary
            font.pixelSize: 13
        }

        ColumnLayout {
            visible: ((card.cardData && card.cardData.items) ? card.cardData.items.length : 0) > 0
            Layout.fillWidth: true
            spacing: 5
            Repeater {
                model: (card.cardData && card.cardData.items) ? card.cardData.items : []
                delegate: RowLayout {
                    required property var modelData
                    readonly property string iTone: modelData.tone || "neutral"
                    readonly property color valColor: iTone === "success" ? theme.success
                        : iTone === "danger" ? theme.danger
                        : iTone === "warning" ? theme.warning
                        : iTone === "info" ? (theme.sandstone ? theme.info : theme.accentSoft) : theme.text
                    Layout.fillWidth: true
                    spacing: 10
                    Text {
                        text: modelData.label || ""
                        textFormat: Text.PlainText
                        color: theme.muted
                        font.pixelSize: 12
                        Layout.preferredWidth: Math.min(200, implicitWidth + 4)
                        elide: Text.ElideRight
                    }
                    Text {
                        Layout.fillWidth: true
                        text: modelData.value || ""
                        textFormat: Text.PlainText
                        wrapMode: Text.WordWrap
                        color: valColor
                        font.pixelSize: 12
                        font.weight: iTone !== "neutral" ? Font.DemiBold : Font.Normal
                    }
                }
            }
        }
    }
}

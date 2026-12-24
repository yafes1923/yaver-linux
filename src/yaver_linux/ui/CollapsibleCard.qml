import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SurfaceCard {
    id: card
    property string title: ""
    property string subtitle: ""
    property string glyph: ""
    property string toggleObjectName: ""
    property bool expanded: false
    default property alias content: body.data

    implicitHeight: layout.implicitHeight + 16
    radius: SharedTheme.radiusCard
    color: SharedTheme.surface
    border.color: SharedTheme.border

    data: [ColumnLayout {
        id: layout
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: 8
        spacing: card.expanded ? 8 : 0

        Button {
            id: headerButton
            objectName: card.toggleObjectName
            Layout.fillWidth: true
            implicitHeight: Math.max(38, headerRow.implicitHeight + 10)
            hoverEnabled: true
            focusPolicy: Qt.StrongFocus
            Accessible.name: card.title
            Accessible.description: card.expanded ? "Bölümü kapat" : "Bölümü aç"
            Accessible.expanded: card.expanded
            onClicked: card.expanded = !card.expanded

            contentItem: RowLayout {
                id: headerRow
                spacing: 10
                LineIcon {
                    visible: card.glyph.length > 0
                    kind: card.glyph
                    Layout.preferredWidth: 17
                    Layout.preferredHeight: 17
                    ink: card.expanded ? SharedTheme.accent : SharedTheme.muted
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Text {
                        Layout.fillWidth: true
                        text: card.title
                        textFormat: Text.PlainText
                        wrapMode: Text.WordWrap
                        color: SharedTheme.text
                        font.pixelSize: 15
                        font.weight: Font.DemiBold
                    }
                    Text {
                        visible: card.subtitle.length > 0
                        Layout.fillWidth: true
                        text: card.subtitle
                        textFormat: Text.PlainText
                        wrapMode: Text.WordWrap
                        color: SharedTheme.muted
                        font.pixelSize: 12
                    }
                }
                LineIcon {
                    kind: card.expanded ? "down" : "right"
                    Layout.preferredWidth: 15
                    Layout.preferredHeight: 15
                    ink: SharedTheme.muted
                }
            }
            background: Rectangle {
                radius: SharedTheme.radiusControl
                color: headerButton.hovered ? SharedTheme.buttonHover : "transparent"
                border.width: headerButton.activeFocus ? 1.5 : 0
                border.color: SharedTheme.accent
            }
        }

        Rectangle {
            visible: card.expanded
            Layout.fillWidth: true
            height: 1
            color: SharedTheme.borderSubtle
        }

        ColumnLayout {
            id: body
            Layout.fillWidth: true
            Layout.leftMargin: 6
            Layout.rightMargin: 6
            Layout.bottomMargin: 4
            visible: card.expanded
            spacing: 10
        }
    }]
}

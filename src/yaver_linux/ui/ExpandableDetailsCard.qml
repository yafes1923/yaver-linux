import QtQuick
import QtQuick.Layouts

// Collapsible technical details card (always collapsed by default; body lazily instantiated).
Rectangle {
    id: card
    objectName: "expandableDetailsCard"
    Theme { id: theme }
    required property var detailsData

    property bool expanded: Boolean(detailsData && detailsData.expanded === true)
    readonly property string title: (detailsData && detailsData.title) ? String(detailsData.title) : "Teknik Ayrıntılar"
    readonly property string summary: (detailsData && detailsData.summary) ? String(detailsData.summary) : ""
    readonly property string badge: (detailsData && detailsData.badge) ? String(detailsData.badge) : ""
    readonly property var items: (detailsData && detailsData.items) ? detailsData.items : []
    readonly property string codeText: (detailsData && detailsData.codeText) ? String(detailsData.codeText) : ""
    readonly property string codeLanguage: (detailsData && detailsData.codeLanguage) ? String(detailsData.codeLanguage) : ""
    readonly property string codeHtml: (detailsData && detailsData.codeHtml) ? String(detailsData.codeHtml) : ""

    Layout.fillWidth: true
    implicitHeight: mainCol.implicitHeight + 18
    radius: theme.radius
    color: theme.surfaceAlt
    border.color: card.expanded ? theme.accentBorder : theme.border

    ColumnLayout {
        id: mainCol
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: 9
        spacing: 8

        // Clickable toggle header
        Rectangle {
            objectName: "detailsToggleHeader"
            Accessible.role: Accessible.Button
            Accessible.name: card.title
            Accessible.description: card.expanded ? "Açık" : "Kapalı"
            Accessible.onPressAction: card.expanded = !card.expanded
            Layout.fillWidth: true
            implicitHeight: hdrRow.implicitHeight + 10
            radius: theme.radiusControl
            color: hdrMouse.containsMouse ? theme.buttonHover : "transparent"

            ClickArea {
                id: hdrMouse
                onClicked: card.expanded = !card.expanded
            }

            RowLayout {
                id: hdrRow
                anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                anchors.leftMargin: 6; anchors.rightMargin: 6
                spacing: 8

                LineIcon {
                    kind: card.expanded ? "down" : "right"
                    Layout.preferredWidth: 15; Layout.preferredHeight: 15
                    ink: theme.accent
                }

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Text {
                        Layout.fillWidth: true
                        text: card.title
                        textFormat: Text.PlainText
                        color: theme.text
                        font.pixelSize: 13
                        font.weight: Font.DemiBold
                        elide: Text.ElideRight
                    }
                    Text {
                        visible: card.summary.length > 0 && !card.expanded
                        Layout.fillWidth: true
                        text: card.summary
                        textFormat: Text.PlainText
                        color: theme.muted
                        font.pixelSize: 11
                        elide: Text.ElideRight
                    }
                }

                Rectangle {
                    visible: card.badge.length > 0
                    radius: 5
                    color: theme.raised
                    border.color: theme.border
                    implicitWidth: bTxt.implicitWidth + 10
                    implicitHeight: 20
                    Text {
                        id: bTxt
                        anchors.centerIn: parent
                        text: card.badge
                        textFormat: Text.PlainText
                        color: theme.textSecondary
                        font.pixelSize: 10
                    }
                }

                Text {
                    text: card.expanded ? "Gizle" : "Göster"
                    textFormat: Text.PlainText
                    color: theme.accentSoft
                    font.pixelSize: 11
                    font.weight: Font.Medium
                }
            }
        }

        // Lazily instantiated technical details body
        Loader {
            id: bodyLoader
            objectName: "detailsBodyLoader"
            Layout.fillWidth: true
            active: card.expanded
            visible: active
            sourceComponent: ColumnLayout {
                spacing: 8

                Rectangle {
                    Layout.fillWidth: true
                    height: 1
                    color: theme.borderSubtle
                }

                Text {
                    visible: card.summary.length > 0
                    Layout.fillWidth: true
                    text: card.summary
                    textFormat: Text.PlainText
                    color: theme.textSecondary
                    font.pixelSize: 12
                    wrapMode: Text.WordWrap
                }

                ColumnLayout {
                    visible: card.items.length > 0
                    Layout.fillWidth: true
                    spacing: 5
                    Repeater {
                        model: card.items
                        delegate: RowLayout {
                            required property var modelData
                            Layout.fillWidth: true
                            spacing: 10
                            Text {
                                visible: String(modelData.label || "").length > 0
                                text: String(modelData.label || "")
                                textFormat: Text.PlainText
                                color: theme.muted
                                font.pixelSize: 11
                                Layout.preferredWidth: Math.min(180, implicitWidth + 4)
                                elide: Text.ElideRight
                            }
                            Text {
                                Layout.fillWidth: true
                                text: String(modelData.value || "")
                                textFormat: Text.PlainText
                                color: theme.text
                                font.family: "monospace"
                                font.pixelSize: 11
                                wrapMode: Text.WordWrap
                            }
                        }
                    }
                }

                CommandField {
                    visible: card.codeText.length > 0
                    Layout.fillWidth: true
                    text: card.codeText
                    label: card.codeLanguage
                    html: card.codeHtml
                    copyObjectName: "copyDetailsCode"
                }
            }
        }
    }
}

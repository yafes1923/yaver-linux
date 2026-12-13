import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: card
    objectName: "tableCard"
    Theme { id: theme }
    required property var tableData
    property bool showSources: false
    property var verifiedSources: []
    property bool copied: false

    readonly property var headers: (tableData && tableData.headers) ? tableData.headers : []
    readonly property var rows: (tableData && tableData.rows) ? tableData.rows : []
    readonly property var alignments: (tableData && tableData.alignments) ? tableData.alignments : []
    readonly property string copyText: (tableData && tableData.copyText) ? String(tableData.copyText) : ""
    readonly property int colCount: Math.max(1, headers.length)

    Layout.fillWidth: true
    implicitHeight: outerCol.implicitHeight + 16
    radius: theme.radius
    color: theme.surfaceAlt
    border.color: theme.border
    clip: true

    Timer { id: copiedTimer; interval: 1400; onTriggered: card.copied = false }

    ColumnLayout {
        id: outerCol
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: 8
        spacing: 6

        RowLayout {
            Layout.fillWidth: true
            spacing: 6
            Text {
                text: card.rows.length + " satır · " + card.headers.length + " sütun"
                textFormat: Text.PlainText
                color: theme.subtle
                font.pixelSize: 10
            }
            Item { Layout.fillWidth: true }
            Text {
                visible: card.copied
                text: "Tablo kopyalandı"
                textFormat: Text.PlainText
                color: theme.success
                font.pixelSize: 11
            }
            IconButton {
                objectName: "copyTableButton"
                glyph: card.copied ? "check" : "copy"
                hint: "Tabloyu kopyala (TSV)"
                enabled: card.copyText.length > 0
                onClicked: {
                    backend.copyText(card.copyText)
                    card.copied = true
                    copiedTimer.restart()
                }
            }
        }

        Flickable {
            id: hScroll
            Layout.fillWidth: true
            implicitHeight: tableCol.implicitHeight
            contentWidth: Math.max(width, tableCol.implicitWidth)
            contentHeight: tableCol.implicitHeight
            flickableDirection: Flickable.HorizontalFlick
            boundsBehavior: Flickable.StopAtBounds
            clip: true
            ScrollBar.horizontal: ScrollBar { policy: hScroll.contentWidth > hScroll.width + 2 ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff }

            readonly property real colWidth: {
                var minPerCol = card.colCount <= 2 ? 180 : (card.colCount <= 4 ? 145 : 130)
                return Math.max(minPerCol, Math.floor(width / card.colCount))
            }

            Column {
                id: tableCol
                width: Math.max(hScroll.width, hScroll.colWidth * card.colCount)
                spacing: 0

                // Header Row
                Rectangle {
                    width: parent.width
                    height: headerRow.implicitHeight + 14
                    color: theme.raised
                    radius: 6
                    Row {
                        id: headerRow
                        anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                        Repeater {
                            model: card.headers
                            delegate: Item {
                                required property var modelData
                                required property int index
                                width: hScroll.colWidth
                                implicitHeight: hdrTxt.implicitHeight
                                Text {
                                    id: hdrTxt
                                    anchors.left: parent.left; anchors.right: parent.right
                                    anchors.leftMargin: 10; anchors.rightMargin: 10
                                    text: String(modelData || "")
                                    textFormat: Text.PlainText
                                    wrapMode: Text.WrapAtWordBoundaryOrAnywhere
                                    horizontalAlignment: (card.alignments[index] === "right") ? Text.AlignRight
                                        : (card.alignments[index] === "center") ? Text.AlignHCenter : Text.AlignLeft
                                    color: theme.accentSoft
                                    font.family: "Noto Sans"
                                    font.pixelSize: 12
                                    font.weight: Font.DemiBold
                                }
                            }
                        }
                    }
                }

                // Body Rows
                Repeater {
                    model: card.rows
                    delegate: Rectangle {
                        id: rowBox
                        required property var modelData
                        required property int index
                        width: tableCol.width
                        height: cellsRow.implicitHeight + 12
                        color: index % 2 === 1 ? theme.inputBg : "transparent"
                        Rectangle {
                            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                            height: 1; color: theme.borderSubtle
                        }
                        Row {
                            id: cellsRow
                            anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                            Repeater {
                                model: rowBox.modelData
                                delegate: Item {
                                    required property var modelData
                                    required property int index
                                    width: hScroll.colWidth
                                    implicitHeight: cellTxt.implicitHeight
                                    TextEdit {
                                        id: cellTxt
                                        anchors.left: parent.left; anchors.right: parent.right
                                        anchors.leftMargin: 10; anchors.rightMargin: 10
                                        readOnly: true
                                        selectByMouse: true
                                        wrapMode: TextEdit.WrapAtWordBoundaryOrAnywhere
                                        textFormat: TextEdit.RichText
                                        text: backend.messageHtml(String(modelData || ""), card.showSources, card.verifiedSources)
                                        horizontalAlignment: (card.alignments[index] === "right") ? TextEdit.AlignRight
                                            : (card.alignments[index] === "center") ? TextEdit.AlignHCenter : TextEdit.AlignLeft
                                        color: theme.text
                                        font.family: (card.alignments[index] === "right") ? "monospace" : "Noto Sans"
                                        font.pixelSize: 12
                                        onLinkActivated: function(link) { backend.openSource(link) }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

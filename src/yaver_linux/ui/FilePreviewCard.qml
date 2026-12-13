import QtQuick
import QtQuick.Layouts

Rectangle {
    id: card
    objectName: "filePreviewCard"
    Theme { id: theme }
    required property var fileData

    Layout.fillWidth: true
    implicitHeight: mainCol.implicitHeight + 24
    radius: theme.radius
    color: theme.surfaceAlt
    border.color: theme.accentBorder

    ColumnLayout {
        id: mainCol
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: 12
        spacing: 10

        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            Rectangle {
                Layout.preferredWidth: 38; Layout.preferredHeight: 38
                radius: 8
                color: theme.raised
                border.color: theme.accentBorder
                Text {
                    anchors.centerIn: parent
                    text: ((card.fileData && card.fileData.ext) ? String(card.fileData.ext).toUpperCase() : "DOSYA").slice(0, 5)
                    textFormat: Text.PlainText
                    color: theme.accentSoft
                    font.family: "monospace"
                    font.pixelSize: 11
                    font.weight: Font.Bold
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                Text {
                    objectName: "filePreviewName"
                    Layout.fillWidth: true
                    text: (card.fileData && card.fileData.name) ? String(card.fileData.name) : "Oluşturulan dosya"
                    textFormat: Text.PlainText
                    elide: Text.ElideMiddle
                    color: theme.text
                    font.pixelSize: 13
                    font.weight: Font.DemiBold
                }
                Text {
                    Layout.fillWidth: true
                    text: ((card.fileData && card.fileData.typeLabel) ? card.fileData.typeLabel : "Dosya")
                        + " · " + ((card.fileData && card.fileData.sizeLabel) ? card.fileData.sizeLabel : "")
                        + ((card.fileData && card.fileData.pageCount > 0) ? (" · " + card.fileData.pageCount + " sayfa") : "")
                    textFormat: Text.PlainText
                    color: theme.muted
                    font.pixelSize: 11
                }
                Text {
                    Layout.fillWidth: true
                    text: (card.fileData && card.fileData.path) ? String(card.fileData.path) : ""
                    textFormat: Text.PlainText
                    elide: Text.ElideMiddle
                    color: theme.subtle
                    font.family: "monospace"
                    font.pixelSize: 10
                }
            }
        }

        // Verified PDF page-1 or local image thumbnail preview
        Rectangle {
            visible: !!(card.fileData && card.fileData.previewImage)
            Layout.fillWidth: true
            implicitHeight: Math.min(260, Math.max(150, thumb.implicitHeight + 12))
            radius: 8
            color: theme.inputBg
            border.color: theme.border
            clip: true
            Image {
                id: thumb
                objectName: "filePreviewImage"
                anchors.fill: parent
                anchors.margins: 6
                source: (card.fileData && card.fileData.previewImage) ? String(card.fileData.previewImage) : ""
                fillMode: Image.PreserveAspectFit
                asynchronous: true
                cache: false
            }
        }

        // Safe bounded document / spreadsheet / text snippet preview
        Rectangle {
            visible: !(card.fileData && card.fileData.previewImage) && !!(card.fileData && card.fileData.previewText)
            Layout.fillWidth: true
            implicitHeight: snippetText.implicitHeight + 16
            radius: 8
            color: theme.inputBg
            border.color: theme.borderSubtle
            Text {
                id: snippetText
                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                anchors.margins: 8
                text: (card.fileData && card.fileData.previewText) ? String(card.fileData.previewText) : ""
                textFormat: Text.PlainText
                wrapMode: Text.WrapAtWordBoundaryOrAnywhere
                color: theme.textSecondary
                font.family: "monospace"
                font.pixelSize: 11
                maximumLineCount: 8
                elide: Text.ElideRight
            }
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            ActionButton {
                objectName: "openGeneratedFileButton"
                text: "Dosyayı aç"
                primary: true
                implicitHeight: 30
                onClicked: backend.openGeneratedFile(card.fileData.path)
            }
            ActionButton {
                objectName: "openGeneratedFolderButton"
                text: "Klasörü aç"
                quiet: true
                implicitHeight: 30
                onClicked: backend.openContainingFolder(card.fileData.path)
            }
            Item { Layout.fillWidth: true }
            Text {
                text: "Doğrulandı"
                textFormat: Text.PlainText
                color: theme.success
                font.pixelSize: 11
                font.weight: Font.Medium
            }
        }
    }
}

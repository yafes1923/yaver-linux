import QtQuick
import QtQuick.Layouts

// Results of one answer. One file: a compact row plus its picture or text excerpt; several files: one card, one row each.
Rectangle {
    id: card
    objectName: "filePreviewCard"
    Theme { id: theme }
    required property var files
    readonly property bool single: files.length === 1

    implicitHeight: rows.implicitHeight + 16
    radius: theme.radius
    color: theme.surfaceAlt
    border.color: theme.border

    ColumnLayout {
        id: rows
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
        spacing: 8
        Repeater {
            model: card.files
            delegate: ColumnLayout {
                id: entry
                required property var modelData
                Layout.fillWidth: true
                spacing: 8
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Rectangle {
                        Layout.preferredWidth: 38; Layout.preferredHeight: 30
                        radius: 6
                        color: theme.raised
                        Text {
                            anchors.centerIn: parent
                            text: String(entry.modelData.ext || "dosya").toUpperCase().slice(0, 5)
                            textFormat: Text.PlainText
                            color: theme.accentSoft
                            font { family: "monospace"; pixelSize: 10; weight: Font.Bold }
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 0
                        Text {
                            objectName: "filePreviewName"
                            Layout.fillWidth: true
                            text: String(entry.modelData.name || "Dosya")
                            textFormat: Text.PlainText
                            elide: Text.ElideMiddle
                            color: theme.text
                            font { pixelSize: 13; weight: Font.DemiBold }
                        }
                        Text {
                            objectName: "filePreviewFacts"
                            Layout.fillWidth: true
                            text: [entry.modelData.typeLabel, entry.modelData.sizeLabel,
                                   entry.modelData.pageCount > 0 ? entry.modelData.pageCount + " sayfa" : ""].filter(Boolean).join(" · ")
                            textFormat: Text.PlainText
                            elide: Text.ElideRight
                            color: theme.muted
                            font.pixelSize: 11
                        }
                    }
                    ActionButton {
                        objectName: "openGeneratedFileButton"
                        // A script is never run from the chat; its folder opens instead.
                        visible: entry.modelData.openable !== false
                        text: "Aç"
                        Accessible.name: "Dosyayı aç: " + String(entry.modelData.name || "")
                        compact: true
                        onClicked: backend.openGeneratedFile(entry.modelData.path)
                    }
                    ActionButton {
                        objectName: "openGeneratedFolderButton"
                        text: "Klasör"
                        Accessible.name: "Klasörü aç: " + String(entry.modelData.name || "")
                        compact: true; quiet: true
                        onClicked: backend.openContainingFolder(entry.modelData.path)
                    }
                }
                Image {
                    objectName: "filePreviewImage"
                    visible: card.single && source.toString().length > 0
                    Layout.fillWidth: true
                    Layout.preferredHeight: implicitWidth > 0 ? Math.min(300, width * implicitHeight / implicitWidth) : 0
                    source: card.single ? String(entry.modelData.previewImage || "") : ""
                    fillMode: Image.PreserveAspectFit
                    horizontalAlignment: Image.AlignLeft
                    asynchronous: true
                    cache: false
                }
                Text {
                    objectName: "filePreviewSnippet"
                    visible: card.single && !entry.modelData.previewImage && text.length > 0
                    Layout.fillWidth: true
                    text: String(entry.modelData.previewText || "")
                    textFormat: Text.PlainText
                    wrapMode: Text.WrapAtWordBoundaryOrAnywhere
                    color: theme.textSecondary
                    font { family: "monospace"; pixelSize: 11 }
                    maximumLineCount: 8
                    elide: Text.ElideRight
                }
            }
        }
    }
}

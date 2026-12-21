import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Results of one answer. One file: a compact row plus its picture or expandable text excerpt; several files: one card, one row each.
Rectangle {
    id: card
    objectName: "filePreviewCard"
    Theme { id: theme }
    required property var files
    readonly property bool single: files.length === 1

    Layout.fillWidth: true
    implicitHeight: rows.implicitHeight + 16
    radius: theme.radius
    color: theme.surfaceAlt
    border.color: theme.border

    function categoryAccent(cat) {
        if (cat === "pdf") return theme.danger
        if (cat === "presentation") return theme.warning
        if (cat === "spreadsheet") return theme.success
        if (cat === "document") return theme.info
        return theme.accentSoft
    }

    ColumnLayout {
        id: rows
        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
        spacing: 8
        Repeater {
            model: card.files
            delegate: ColumnLayout {
                id: entry
                required property var modelData
                property bool previewExpanded: false
                readonly property string snippet: String(entry.modelData.previewText || "")
                readonly property bool hasLongSnippet: snippet.length > 240 || snippet.split("\n").length > 5
                readonly property string unitLbl: String(entry.modelData.unitLabel || "sayfa")
                readonly property color badgeInk: card.categoryAccent(String(entry.modelData.category || ""))
                Layout.fillWidth: true
                spacing: 8
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Rectangle {
                        Layout.preferredWidth: 44; Layout.preferredHeight: 30
                        radius: 6
                        color: theme.raised
                        border.color: Qt.rgba(entry.badgeInk.r, entry.badgeInk.g, entry.badgeInk.b, 0.45)
                        Text {
                            anchors.centerIn: parent
                            text: String(entry.modelData.ext || "dosya").toUpperCase().slice(0, 5)
                            textFormat: Text.PlainText
                            color: entry.badgeInk
                            font { family: "monospace"; pixelSize: 10; weight: Font.Bold }
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 1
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
                            text: [
                                entry.modelData.typeLabel,
                                entry.modelData.sizeLabel,
                                (entry.modelData.pageCount && Number(entry.modelData.pageCount) > 0)
                                    ? (String(entry.modelData.pageCount) + " " + entry.unitLbl)
                                    : ""
                            ].filter(Boolean).join(" · ")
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
                        onClicked: if (typeof backend !== "undefined" && backend) backend.openGeneratedFile(entry.modelData.path)
                    }
                    ActionButton {
                        objectName: "openGeneratedFolderButton"
                        text: "Klasör"
                        Accessible.name: "Klasörü aç: " + String(entry.modelData.name || "")
                        compact: true; quiet: true
                        onClicked: if (typeof backend !== "undefined" && backend) backend.openContainingFolder(entry.modelData.path)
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
                Rectangle {
                    visible: (card.single || entry.previewExpanded) && !entry.modelData.previewImage && entry.snippet.length > 0
                    Layout.fillWidth: true
                    implicitHeight: snippetCol.implicitHeight + 14
                    radius: 8
                    color: theme.codeBg
                    border.color: theme.borderSubtle
                    ColumnLayout {
                        id: snippetCol
                        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                        anchors.margins: 8
                        spacing: 6
                        Text {
                            objectName: "filePreviewSnippet"
                            Layout.fillWidth: true
                            text: entry.snippet
                            textFormat: Text.PlainText
                            wrapMode: Text.WrapAtWordBoundaryOrAnywhere
                            color: theme.textSecondary
                            font { family: "monospace"; pixelSize: 11 }
                            maximumLineCount: entry.previewExpanded ? 60 : 6
                            elide: Text.ElideRight
                        }
                        ActionButton {
                            objectName: "toggleFilePreviewButton"
                            visible: entry.hasLongSnippet
                            text: entry.previewExpanded ? "Önizlemeyi daralt" : "Önizlemeyi genişlet"
                            compact: true
                            quiet: true
                            implicitHeight: 26
                            onClicked: entry.previewExpanded = !entry.previewExpanded
                        }
                    }
                }
                ActionButton {
                    visible: !card.single && !entry.modelData.previewImage && entry.snippet.length > 0 && !entry.previewExpanded
                    text: "Metin önizlemesi"
                    compact: true
                    quiet: true
                    implicitHeight: 26
                    onClicked: entry.previewExpanded = true
                }
            }
        }
    }
}

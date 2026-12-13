import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SurfaceCard {
    id: field
    Theme { id: theme }
    property string text: ""
    property string label: ""
    property string html: ""
    property string copyObjectName: "copyCommand"
    property bool copied: false
    readonly property string themeKey: backend.themeName
    readonly property string languageLabel: {
        const language = field.label.toLowerCase()
        if (["sh", "bash", "shell", "console", "zsh", "fish"].includes(language))
            return field.label.toLowerCase() === "fish" ? "Fish" : "Komut"
        if (["python", "py", "javascript", "js", "typescript", "ts", "json", "yaml",
            "toml", "html", "css", "sql", "cpp", "c", "rust", "go", "kotlin", "java", "qml", "markdown", "md"].includes(language))
            return field.label
        return field.label.length > 0 ? "Kod" : ""
    }
    readonly property bool copyable: text.length > 0 && backend.commandPreviewAllowed(text)
    readonly property string renderedHtml: {
        void(themeKey)
        if (!copyable) return ""
        if (html && html.length > 0) return html
        return backend.highlightCodeHtml(text, label)
    }
    visible: text.length > 0
    implicitHeight: outerCol.implicitHeight + 12
    radius: theme.radiusControl
    color: theme.codeBg
    border.color: theme.border

    ColumnLayout {
        id: outerCol
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: 6
        spacing: 4

        RowLayout {
            Layout.fillWidth: true
            Layout.leftMargin: 4
            spacing: 6
            Rectangle {
                visible: field.languageLabel.length > 0
                radius: 5
                color: theme.raised
                border.color: theme.borderSubtle
                implicitWidth: langTxt.implicitWidth + 10
                implicitHeight: 20
                Text {
                    id: langTxt
                    anchors.centerIn: parent
                    text: field.languageLabel
                    textFormat: Text.PlainText
                    color: theme.accentSoft
                    font.family: "monospace"
                    font.pixelSize: 10
                    font.weight: Font.Medium
                }
            }
            Item { Layout.fillWidth: true }
            Text {
                objectName: "commandCopiedFeedback"
                opacity: field.copied ? 1 : 0
                text: "Kopyalandı"
                color: theme.success
                font.pixelSize: theme.fontSmall
            }
            IconButton {
                objectName: field.copyObjectName
                glyph: field.copied ? "check" : "copy"
                hint: field.copied ? "Kopyalandı" : "Kodu kopyala"
                enabled: field.copyable
                onClicked: {
                    if (backend.copyCommandText(field.text)) {
                        field.copied = true
                        feedback.restart()
                    }
                }
            }
        }

        Flickable {
            id: codeFlick
            Layout.fillWidth: true
            Layout.leftMargin: 4
            Layout.rightMargin: 4
            Layout.bottomMargin: 4
            implicitHeight: Math.min(420, codeEdit.implicitHeight + 4)
            contentWidth: Math.max(width, codeEdit.implicitWidth + 8)
            contentHeight: codeEdit.implicitHeight + 4
            flickableDirection: contentHeight > height + 2 ? Flickable.AutoFlickIfNeeded : Flickable.HorizontalFlick
            boundsBehavior: Flickable.StopAtBounds
            clip: true
            ScrollBar.horizontal: ScrollBar { policy: codeFlick.contentWidth > codeFlick.width + 2 ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff }
            ScrollBar.vertical: ScrollBar { policy: codeFlick.contentHeight > codeFlick.height + 2 ? ScrollBar.AsNeeded : ScrollBar.AlwaysOff }

            TextEdit {
                id: codeEdit
                objectName: "codeBlockText"
                width: Math.max(codeFlick.width, implicitWidth)
                text: field.copyable
                    ? (field.renderedHtml.length > 0 ? field.renderedHtml : field.text)
                    : "Gizli bilgi içeren komut gösterilmiyor."
                textFormat: (field.copyable && field.renderedHtml.length > 0) ? TextEdit.RichText : TextEdit.PlainText
                wrapMode: TextEdit.NoWrap
                readOnly: true
                selectByMouse: true
                color: theme.text
                font.family: "monospace"
                font.pixelSize: theme.fontSmall
            }
        }
    }
    Timer { id: feedback; interval: 1400; onTriggered: field.copied = false }
    onTextChanged: { copied = false; feedback.stop() }
}

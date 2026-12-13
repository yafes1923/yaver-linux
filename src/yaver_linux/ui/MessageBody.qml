import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: body
    Theme { id: theme }
    property string message: ""
    property int messageIndex: -1
    property bool showSources: false
    property bool explicitLinks: false
    property bool plain: false
    property bool streaming: false
    property var verifiedSources: []
    // During active token streaming, render via the single lightweight RichMessage
    // (avoiding Repeater/Loader destruction churn at 10-25Hz). The instant streaming
    // finishes, upgrade cleanly once into interactive TableCard/ChartCard/CommandField blocks.
    readonly property bool needsRichBlocks: !plain && !streaming && (
        message.includes("```")
        || message.includes("\n|")
        || message.startsWith("|")
    )
    readonly property string themeKey: backend.themeName
    readonly property var segments: {
        void(themeKey)
        return needsRichBlocks ? backend.richMessageBlocks(message, showSources, streaming) : []
    }
    Layout.fillWidth: true
    spacing: 8

    component RichMessage: TextEdit {
        id: richEdit
        property string part: body.message
        objectName: "messageText"
        Layout.fillWidth: true
        Layout.minimumWidth: 0
        Layout.preferredWidth: 0
        readonly property string themeKey: backend.themeName
        text: (themeKey, body.plain ? part : backend.messageHtml(part, body.showSources, body.verifiedSources, body.explicitLinks))
        textFormat: body.plain ? TextEdit.PlainText : TextEdit.RichText
        readOnly: true
        selectByMouse: true
        wrapMode: TextEdit.WrapAtWordBoundaryOrAnywhere
        color: theme.text
        font.family: "Noto Sans"; font.pixelSize: 15
        onLinkActivated: function(link) { backend.openSource(link) }

        MouseArea {
            anchors.fill: parent
            acceptedButtons: Qt.RightButton
            onPressed: function(mouse) {
                richContextMenu.popup()
                mouse.accepted = true
            }
        }
        Menu {
            id: richContextMenu
            objectName: "messageContextMenu"
            background: Rectangle {
                implicitWidth: 184
                color: theme.surface
                border.color: theme.border
                radius: theme.radiusControl
            }
            MenuItem {
                objectName: "contextCopySelection"
                text: "Seçili metni kopyala"
                enabled: richEdit.selectedText.length > 0
                onTriggered: richEdit.copy()
                contentItem: Text {
                    text: parent.text
                    color: parent.enabled ? theme.text : theme.subtle
                    font.pixelSize: 12
                    verticalAlignment: Text.AlignVCenter
                    leftPadding: 8
                }
            }
            MenuItem {
                objectName: "contextCopyMessage"
                text: "Mesajı kopyala"
                enabled: body.messageIndex >= 0
                onTriggered: backend.copyChatMessage(body.messageIndex)
                contentItem: Text {
                    text: parent.text
                    color: parent.enabled ? theme.text : theme.subtle
                    font.pixelSize: 12
                    verticalAlignment: Text.AlignVCenter
                    leftPadding: 8
                }
            }
        }
    }

    RichMessage { visible: body.segments.length === 0 }
    Repeater {
        model: body.segments
        delegate: Loader {
            id: segment
            required property var modelData
            Layout.fillWidth: true
            Layout.minimumWidth: 0
            Layout.preferredWidth: 0
            readonly property string segType: modelData.type || (modelData.code ? "code" : "markdown")
            visible: segType !== "markdown" || (modelData.text || "").trim().length > 0
            active: visible
            sourceComponent: segType === "code" ? commandComp
                : segType === "table" ? tableComp
                : segType === "chart" ? chartComp
                : segType === "weather" ? weatherComp
                : segType === "card" ? cardComp
                : proseComp

            Component {
                id: commandComp
                CommandField {
                    text: segment.modelData.text || ""
                    label: segment.modelData.language || ""
                    html: segment.modelData.html || ""
                    copyObjectName: "copyCode"
                }
            }
            Component {
                id: tableComp
                TableCard {
                    tableData: segment.modelData
                    showSources: body.showSources
                    verifiedSources: body.verifiedSources
                }
            }
            Component {
                id: chartComp
                ChartCard {
                    chartData: segment.modelData
                }
            }
            Component {
                id: weatherComp
                WeatherCard {
                    weatherData: segment.modelData
                }
            }
            Component {
                id: cardComp
                InfoBlockCard {
                    cardData: segment.modelData
                }
            }
            Component {
                id: proseComp
                RichMessage { width: segment.width; part: segment.modelData.text || "" }
            }
        }
    }
}

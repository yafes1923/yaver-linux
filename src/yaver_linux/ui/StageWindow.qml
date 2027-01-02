import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// The window Yaver works in, seen from inside Yaver: a page, the output of a command or a picture of the screen.
Rectangle {
    id: frame
    property var info: ({})
    readonly property string app: String((info && info.app) || "")
    readonly property string picture: String((info && info.image) || "")
    readonly property string output: String((info && info.text) || "")
    readonly property bool failed: info && info.exitCode !== undefined && info.exitCode !== null && Number(info.exitCode) !== 0
    property real maxBody: 430
    // A picture is never wider than its own shape allows at this height: no empty edges beside it.
    readonly property real fitWidth: picture.length > 0 && shot.implicitHeight > 0 ? maxBody * shot.implicitWidth / shot.implicitHeight : 100000

    objectName: "stageWindow"
    implicitHeight: bar.height + body.height
    radius: 14
    color: SharedTheme.stageCard
    border.color: failed ? SharedTheme.danger : Qt.rgba(1, 1, 1, 0.12)
    clip: true

    RowLayout {
        id: bar
        anchors { left: parent.left; right: parent.right; top: parent.top; leftMargin: 14; rightMargin: 14 }
        height: 40
        spacing: 10
        LineIcon {
            Layout.preferredWidth: 16; Layout.preferredHeight: 16
            kind: frame.app === "terminal" ? "terminal" : frame.app === "browser" ? "globe" : "screen"
            ink: SharedTheme.stageAccent
        }
        Text {
            objectName: "stageWindowTitle"
            Layout.maximumWidth: frame.width * 0.45
            text: String((frame.info && frame.info.title) || (frame.app === "browser" ? "Tarayıcı" : ""))
            textFormat: Text.PlainText
            color: SharedTheme.stageText
            font.pixelSize: 13; font.weight: Font.DemiBold
            elide: Text.ElideRight
        }
        Text {
            Layout.fillWidth: true
            text: String((frame.info && frame.info.address) || "")
            textFormat: Text.PlainText
            color: SharedTheme.stageMuted
            font.family: frame.app === "terminal" ? "monospace" : "Noto Sans"
            font.pixelSize: 12
            elide: Text.ElideMiddle
        }
        Text {
            visible: frame.app === "terminal" && frame.info.exitCode !== undefined && frame.info.exitCode !== null
            text: frame.failed ? "Çıkış kodu " + frame.info.exitCode : "Bitti"
            color: frame.failed ? SharedTheme.danger : SharedTheme.success
            font.pixelSize: 12
        }
    }
    Rectangle {
        anchors { left: parent.left; right: parent.right; top: bar.bottom }
        height: 1; color: Qt.rgba(1, 1, 1, 0.08)
        visible: body.height > 0
    }
    Item {
        id: body
        anchors { left: parent.left; right: parent.right; top: bar.bottom; topMargin: 1; leftMargin: 1; rightMargin: 1 }
        height: frame.picture.length > 0 ? Math.min(frame.maxBody, shot.sourceSize.width > 0 ? width * shot.implicitHeight / Math.max(1, shot.implicitWidth) : width * 0.56)
              : frame.output.length > 0 ? Math.min(Math.min(300, frame.maxBody), lines.implicitHeight + 24) : 0
        Behavior on height { NumberAnimation { duration: SharedTheme.motion } }
        Image {
            id: shot
            objectName: "stageWindowPicture"
            anchors.fill: parent
            visible: frame.picture.length > 0
            source: frame.picture
            sourceSize.width: 1280
            asynchronous: true
            cache: false
            fillMode: Image.PreserveAspectFit
            verticalAlignment: Image.AlignTop
            opacity: status === Image.Ready ? 1 : 0
            Behavior on opacity { NumberAnimation { duration: SharedTheme.motion * 2 } }
        }
        Flickable {
            id: scroll
            anchors.fill: parent
            anchors.margins: 12
            visible: frame.picture.length === 0
            clip: true
            contentHeight: lines.implicitHeight
            boundsBehavior: Flickable.StopAtBounds
            ScrollBar.vertical: UiScrollBar {}
            TextEdit {
                id: lines
                objectName: "stageWindowOutput"
                width: scroll.width - 10
                text: frame.output
                textFormat: TextEdit.PlainText
                readOnly: true; selectByMouse: true
                wrapMode: TextEdit.WrapAnywhere
                color: SharedTheme.stageText
                font.family: "monospace"; font.pixelSize: 12
            }
        }
    }
}

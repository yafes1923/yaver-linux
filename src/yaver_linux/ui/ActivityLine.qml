import QtQuick

// What Yaver is doing now, on every page. Nothing is drawn while it rests; the only thing that moves is a second counter.
Item {
    id: line
    readonly property var now: typeof backend !== "undefined" && backend && backend.activity ? backend.activity : null
    readonly property string state_: now ? now.state : "idle"
    readonly property bool working: now ? now.working : false
    readonly property bool shown: working || ["approval", "speaking", "listening", "error"].indexOf(state_) >= 0
    readonly property string timeText: !working || seconds < 3 ? "" : seconds < 60 ? seconds + " sn" : Math.floor(seconds / 60) + " dk " + seconds % 60 + " sn"
    property int seconds: 0
    property bool roomy: true  // one line of detail in a low window, so the side bar's footer stays in view
    signal pressed()

    visible: shown
    implicitHeight: shown ? col.implicitHeight + 20 : 0
    Accessible.role: Accessible.StaticText
    Accessible.name: !shown ? "" : "Yaver: " + now.label + (now.detail ? ". " + now.detail : "")

    function count() { seconds = now ? Math.max(0, Math.floor((Date.now() - now.since) / 1000)) : 0 }
    Timer { interval: 1000; repeat: true; triggeredOnStart: true; running: line.working && line.visible && Qt.application.state === Qt.ApplicationActive; onTriggered: line.count() }

    Rectangle {
        anchors.fill: parent; radius: SharedTheme.radiusControl
        color: area.containsMouse ? SharedTheme.navHover : SharedTheme.surfaceAlt
        Rectangle { x: 0; y: 10; width: 3; height: parent.height - 20; radius: 1.5; color: line.now ? line.now.color : "transparent" }
    }
    Column {
        id: col
        anchors { left: parent.left; right: parent.right; verticalCenter: parent.verticalCenter; leftMargin: 14; rightMargin: 10 }
        spacing: 3
        Item {
            width: parent.width; height: name.implicitHeight
            Text { id: name; objectName: "activityLabel"; text: line.shown ? line.now.label : ""; color: SharedTheme.text; font.pixelSize: 13; font.weight: Font.DemiBold }
            Text { objectName: "activitySeconds"; anchors.right: parent.right; anchors.baseline: name.baseline; text: line.timeText; color: SharedTheme.muted; font.pixelSize: 12 }
        }
        Text {
            objectName: "activityDetail"
            visible: text.length > 0; width: parent.width; textFormat: Text.PlainText
            text: !line.shown ? "" : line.state_ === "approval" ? "Devam etmesi için kararın gerekiyor" : line.now.detail
            color: SharedTheme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; maximumLineCount: line.roomy ? 2 : 1; elide: Text.ElideRight
        }
    }
    MouseArea { id: area; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: line.pressed() }
}

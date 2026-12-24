import QtQuick

// The click area of a drawn button or card that also answers the keyboard: the parent joins the Tab order,
// Space and Enter do what a click does, and a ring shows where the keyboard is.
// Not for consent, Root or destructive actions; those are ActionButtons with their own rules.
MouseArea {
    id: area
    anchors.fill: parent
    hoverEnabled: true
    cursorShape: Qt.PointingHandCursor

    Component.onCompleted: {
        parent.activeFocusOnTab = true  // for good: Qt refuses to take it back from the item that has the focus
        parent.Keys.forwardTo = [keys]
    }
    Item {
        id: keys
        Keys.onPressed: event => {
            if (!area.enabled || (event.key !== Qt.Key_Space && event.key !== Qt.Key_Return && event.key !== Qt.Key_Enter))
                return
            event.accepted = true
            if (!event.isAutoRepeat) area.clicked(null)
        }
    }
    Rectangle {
        anchors.fill: parent
        anchors.margins: -3
        visible: area.parent.activeFocus
        color: "transparent"
        radius: (area.parent.radius || 0) + 3
        border.width: 2
        border.color: SharedTheme.accent
    }
}

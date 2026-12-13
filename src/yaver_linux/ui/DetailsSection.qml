import QtQuick
import QtQuick.Layouts

ColumnLayout {
    id: section
    default property alias details: body.data
    property bool expanded: false
    property string title: "Teknik ayrıntılar"
    spacing: 6
    data: [ActionButton {
        objectName: "detailsToggle"
        text: section.title
        glyph: section.expanded ? "down" : "right"
        quiet: true; compact: true
        Accessible.expanded: section.expanded
        onClicked: section.expanded = !section.expanded
    }, ColumnLayout {
        id: body
        Layout.fillWidth: true
        visible: section.expanded
        spacing: 6
    }]
}

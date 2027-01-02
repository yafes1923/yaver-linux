import QtQuick
import QtQuick.Layouts

Rectangle {
    id: card
    objectName: "mapRouteCard"
    Theme { id: theme }
    required property var mapData

    property bool coordsCopied: false
    readonly property string title: (mapData && mapData.title) ? String(mapData.title) : "Konum ve Rota"
    readonly property string location: (mapData && mapData.location) ? String(mapData.location) : ""
    readonly property string origin: (mapData && mapData.origin) ? String(mapData.origin) : ""
    readonly property string destination: (mapData && mapData.destination) ? String(mapData.destination) : ""
    readonly property bool isRoute: Boolean(mapData && mapData.isRoute)
    readonly property string distance: (mapData && mapData.distance) ? String(mapData.distance) : ""
    readonly property string duration: (mapData && mapData.duration) ? String(mapData.duration) : ""
    readonly property string travelMode: (mapData && mapData.travelMode) ? String(mapData.travelMode) : ""
    readonly property var waypoints: (mapData && mapData.waypoints) ? mapData.waypoints : []
    readonly property bool hasCoords: Boolean(mapData && mapData.hasCoords)
    readonly property real lat: (mapData && mapData.lat !== undefined) ? Number(mapData.lat) : 0
    readonly property real lon: (mapData && mapData.lon !== undefined) ? Number(mapData.lon) : 0
    readonly property string coordText: hasCoords ? (lat.toFixed(5) + ", " + lon.toFixed(5)) : ""
    readonly property string mapUrl: (mapData && mapData.mapUrl) ? String(mapData.mapUrl) : ""
    readonly property string note: (mapData && mapData.note) ? String(mapData.note) : ""

    Timer { id: copyReset; interval: 1400; onTriggered: card.coordsCopied = false }

    Layout.fillWidth: true
    Layout.maximumWidth: 680
    implicitHeight: mainCol.implicitHeight + 24
    radius: theme.radius
    color: theme.surfaceAlt
    border.color: theme.border

    ColumnLayout {
        id: mainCol
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: 12
        spacing: 10

        // Header
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            LineIcon {
                kind: "globe"
                Layout.preferredWidth: 18; Layout.preferredHeight: 18
                ink: theme.accent
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                Text {
                    Layout.fillWidth: true
                    text: card.title
                    textFormat: Text.PlainText
                    color: theme.text
                    font.pixelSize: 15
                    font.weight: Font.DemiBold
                    wrapMode: Text.WordWrap
                }
                Text {
                    visible: card.coordText.length > 0
                    text: "Koordinat: " + card.coordText
                    textFormat: Text.PlainText
                    color: theme.muted
                    font.family: "monospace"
                    font.pixelSize: 12
                }
            }
            Rectangle {
                visible: card.travelMode.length > 0
                radius: 6
                color: theme.raised
                border.color: theme.accentBorder
                implicitWidth: modeTxt.implicitWidth + 12
                implicitHeight: 22
                Text {
                    id: modeTxt
                    anchors.centerIn: parent
                    text: card.travelMode
                    textFormat: Text.PlainText
                    color: theme.accentSoft
                    font.pixelSize: 12
                    font.weight: Font.Medium
                }
            }
        }

        // Only what the answer knows: no drawing that looks like a map, and no request to a map server until it is opened.
        Row {
            visible: card.distance.length > 0 || card.duration.length > 0
            spacing: 6
            Rectangle {
                visible: card.distance.length > 0
                radius: 5
                color: theme.raised
                border.color: theme.border
                implicitWidth: distTxt.implicitWidth + 10
                implicitHeight: 20
                Text {
                    id: distTxt
                    anchors.centerIn: parent
                    text: card.distance
                    textFormat: Text.PlainText
                    color: theme.text
                    font.family: "monospace"
                    font.pixelSize: 12
                    font.weight: Font.DemiBold
                }
            }
            Rectangle {
                visible: card.duration.length > 0
                radius: 5
                color: theme.raised
                border.color: theme.accentBorder
                implicitWidth: durTxt.implicitWidth + 10
                implicitHeight: 20
                Text {
                    id: durTxt
                    anchors.centerIn: parent
                    text: card.duration
                    textFormat: Text.PlainText
                    color: theme.accentSoft
                    font.family: "monospace"
                    font.pixelSize: 12
                    font.weight: Font.DemiBold
                }
            }
        }

        // Route Origin / Waypoints / Destination details
        ColumnLayout {
            visible: card.origin.length > 0 || card.destination.length > 0 || card.location.length > 0
            Layout.fillWidth: true
            spacing: 5

            RowLayout {
                visible: card.origin.length > 0
                Layout.fillWidth: true
                spacing: 8
                Rectangle { width: 8; height: 8; radius: 4; color: theme.accent }
                Text { text: "Başlangıç:"; textFormat: Text.PlainText; color: theme.muted; font.pixelSize: 12 }
                Text {
                    Layout.fillWidth: true
                    text: card.origin
                    textFormat: Text.PlainText
                    color: theme.text
                    font.pixelSize: 12
                    font.weight: Font.Medium
                    wrapMode: Text.WordWrap
                }
            }

            Repeater {
                model: card.waypoints
                delegate: RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    spacing: 8
                    Rectangle { width: 6; height: 6; radius: 3; color: theme.muted; Layout.leftMargin: 1 }
                    Text { text: "Durak:"; textFormat: Text.PlainText; color: theme.subtle; font.pixelSize: 12 }
                    Text {
                        Layout.fillWidth: true
                        text: String(modelData || "")
                        textFormat: Text.PlainText
                        color: theme.textSecondary
                        font.pixelSize: 12
                        wrapMode: Text.WordWrap
                    }
                }
            }

            RowLayout {
                visible: card.destination.length > 0
                Layout.fillWidth: true
                spacing: 8
                Rectangle { width: 8; height: 8; radius: 4; color: theme.success }
                Text { text: "Varış:"; textFormat: Text.PlainText; color: theme.muted; font.pixelSize: 12 }
                Text {
                    Layout.fillWidth: true
                    text: card.destination
                    textFormat: Text.PlainText
                    color: theme.text
                    font.pixelSize: 12
                    font.weight: Font.Medium
                    wrapMode: Text.WordWrap
                }
            }

            RowLayout {
                visible: !card.isRoute && card.location.length > 0
                Layout.fillWidth: true
                spacing: 8
                Rectangle { width: 8; height: 8; radius: 4; color: theme.accent }
                Text {
                    Layout.fillWidth: true
                    text: card.location
                    textFormat: Text.PlainText
                    color: theme.text
                    font.pixelSize: 12
                    wrapMode: Text.WordWrap
                }
            }
        }

        Text {
            visible: card.note.length > 0
            Layout.fillWidth: true
            text: card.note
            textFormat: Text.PlainText
            color: theme.textSecondary
            font.pixelSize: 12
            wrapMode: Text.WordWrap
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            ActionButton {
                objectName: "openOsmMapButton"
                visible: card.mapUrl.length > 0
                text: "OpenStreetMap'te Aç ↗"
                glyph: "globe"
                primary: true
                compact: true
                onClicked: if (typeof backend !== "undefined" && backend) backend.openSource(card.mapUrl)
            }
            ActionButton {
                visible: card.coordText.length > 0
                text: card.coordsCopied ? "Koordinat Kopyalandı" : "Koordinatı Kopyala"
                compact: true; quiet: true
                onClicked: {
                    if (typeof backend !== "undefined" && backend && backend.copyText) {
                        backend.copyText(card.coordText)
                        card.coordsCopied = true
                        copyReset.restart()
                    }
                }
            }
            Item { Layout.fillWidth: true }
        }
    }
}

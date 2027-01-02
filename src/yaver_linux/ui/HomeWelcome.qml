import QtQuick

// The empty conversation: a greeting and, under it, a plain list. What it says comes from home.py; nothing here moves by itself.
Item {
    id: welcome
    signal chosen(string text)
    readonly property var home: backend.home
    readonly property var alert: home.alert
    readonly property var work: home.work
    readonly property var chat: home.chat
    readonly property var m: backend.metrics || ({})
    readonly property bool quiet: !alert.title && !work.title && !chat.id
    readonly property bool narrow: width < 520
    readonly property int gutter: narrow ? 0 : 128

    onVisibleChanged: home.setShown(visible)
    Component.onCompleted: home.setShown(visible)
    Component.onDestruction: home.setShown(false)

    // One line of the list: what it is, what it says, and the word for what a press does.
    component Entry: Item {
        id: entry
        property string label: ""
        property color labelInk: SharedTheme.muted
        property string title: ""
        property string note: ""
        property string action: ""
        property real share: -1
        property bool plain: false      // a way to begin, not a thing that happened
        property bool titleQuiet: false
        property string side: ""        // a second, smaller choice about this line
        signal pressed()
        signal sidePressed()
        readonly property bool lit: tap.containsMouse || activeFocus
        readonly property real firstLine: words.y + titleText.y + titleText.contentHeight / Math.max(1, titleText.lineCount) / 2
        width: parent ? parent.width : 0
        height: words.height + (plain ? 16 : 30)
        activeFocusOnTab: true
        Accessible.role: Accessible.Button
        Accessible.name: (label ? label + ": " : "") + title
        Accessible.description: plain ? "Yazı kutusunu doldurur, göndermez." : [note, action].filter(s => s).join(". ")
        Accessible.onPressAction: pressed()
        Keys.onReturnPressed: pressed()
        Keys.onEnterPressed: pressed()
        Keys.onSpacePressed: pressed()

        Rectangle { visible: !entry.plain || entry.label.length > 0; width: parent.width; height: 1; color: SharedTheme.border }
        Rectangle {
            anchors { fill: parent; topMargin: 1; leftMargin: -12; rightMargin: -12 }
            visible: entry.lit; color: SharedTheme.controlSoft; radius: 6
            border.width: entry.activeFocus ? 1.5 : 0; border.color: SharedTheme.accent
        }
        MouseArea { id: tap; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: entry.pressed() }
        Text {
            id: tag
            visible: !welcome.narrow
            y: entry.firstLine - height / 2; width: welcome.gutter - 16
            text: entry.label; elide: Text.ElideRight
            color: entry.labelInk; font.pixelSize: SharedTheme.fontSmall; font.weight: Font.Medium
        }
        Column {
            id: words
            x: welcome.gutter; anchors.verticalCenter: parent.verticalCenter
            width: parent.width - x - (go.visible ? go.width + 20 : 0)
            spacing: 4
            Text {
                visible: welcome.narrow && entry.label.length > 0
                text: entry.label; color: entry.labelInk; font.pixelSize: SharedTheme.fontSmall; font.weight: Font.Medium
            }
            Text {
                id: titleText
                objectName: "homeEntryTitle"
                width: parent.width
                text: entry.title; textFormat: Text.PlainText
                wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight
                color: entry.titleQuiet ? SharedTheme.muted : entry.plain && !entry.lit ? SharedTheme.textSecondary : SharedTheme.text
                font.pixelSize: entry.plain ? SharedTheme.fontBody : SharedTheme.fontHeading
                font.weight: entry.plain || entry.titleQuiet ? Font.Normal : Font.Medium
            }
            Item {
                visible: entry.note.length > 0
                width: parent.width; height: noteText.height
                Text {
                    id: noteText
                    width: Math.min(implicitWidth, parent.width - (sideText.visible ? sideText.width + 14 : 0))
                    text: entry.note; textFormat: Text.PlainText; elide: Text.ElideRight
                    color: SharedTheme.muted; font.pixelSize: SharedTheme.fontSmall
                }
                Text {
                    id: sideText
                    objectName: "homeEntrySide"
                    visible: entry.side.length > 0
                    opacity: entry.titleQuiet || entry.lit || activeFocus || sideTap.containsMouse ? 1 : 0  // offered when the line is looked at
                    x: noteText.width + 14
                    text: entry.side
                    activeFocusOnTab: visible
                    color: sideTap.containsMouse || activeFocus ? SharedTheme.text : SharedTheme.muted
                    font.pixelSize: SharedTheme.fontSmall; font.underline: sideTap.containsMouse || activeFocus
                    Accessible.role: Accessible.Button; Accessible.name: text
                    Accessible.onPressAction: entry.sidePressed()
                    Keys.onReturnPressed: entry.sidePressed()
                    Keys.onSpacePressed: entry.sidePressed()
                    MouseArea { id: sideTap; anchors { fill: parent; margins: -6 } hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: entry.sidePressed() }
                }
            }
            Item {
                visible: entry.share >= 0
                width: parent.width; height: 8
                Rectangle { y: 5; width: parent.width; height: 3; radius: 1.5; color: SharedTheme.controlFirm }
                Rectangle { objectName: "homeWorkShare"; y: 5; width: parent.width * Math.max(0, entry.share); height: 3; radius: 1.5; color: SharedTheme.accent }
            }
        }
        Text {
            id: go
            visible: entry.action.length > 0
            anchors.right: parent.right
            y: entry.firstLine - height / 2
            text: entry.action
            color: entry.lit ? SharedTheme.accent : SharedTheme.textSecondary
            font.pixelSize: SharedTheme.fontSmall; font.weight: Font.Medium
        }
    }

    Column {
        id: sheet
        objectName: "homeSheet"
        width: Math.min(680, parent.width - 48)
        anchors.horizontalCenter: parent.horizontalCenter
        y: Math.max(8, (parent.height - height) * .42)  // the eye rests a little above the middle
        Text {
            objectName: "homeGreeting"
            width: parent.width
            text: welcome.home.greeting; textFormat: Text.PlainText
            wrapMode: Text.Wrap; maximumLineCount: 2; elide: Text.ElideRight
            color: SharedTheme.text; font.pixelSize: SharedTheme.fontGreeting; font.weight: Font.Medium; font.letterSpacing: -.4
            Accessible.role: Accessible.Heading; Accessible.name: text
        }
        Text {
            visible: welcome.quiet
            width: parent.width; topPadding: 6
            text: "Sorunu ya da yapılacak işi aşağıya yaz."
            wrapMode: Text.Wrap
            color: SharedTheme.textSecondary; font.pixelSize: SharedTheme.fontBody
        }
        Item { width: 1; height: welcome.height < 420 ? 16 : 26 }
        // The computer right now: the same readings as the hardware page, taken anyway.
        Grid {
            id: gauges
            objectName: "homeGauges"
            visible: welcome.height >= 420 && !!welcome.m.available
            width: parent.width; columns: welcome.narrow ? 3 : 5; columnSpacing: 20; rowSpacing: 14
            Repeater {
                model: [
                    { name: "İşlemci", value: welcome.m.cpu, unit: "%" },
                    { name: "Ekran kartı", value: (welcome.m.gpu || {}).usage, unit: "%" },
                    { name: "Bellek", value: welcome.m.ram, unit: "%" },
                    { name: "Disk", value: welcome.m.disk, unit: "%" },
                    { name: "Sıcaklık", value: welcome.m.cpuTemp, unit: "°" }]
                delegate: Item {
                    id: gauge
                    required property var modelData
                    objectName: "homeGauge_" + modelData.name
                    readonly property bool known: typeof modelData.value === "number" && isFinite(modelData.value)
                    readonly property real share: known ? Math.max(0, Math.min(1, modelData.value / 100)) : 0
                    width: (gauges.width - gauges.columnSpacing * (gauges.columns - 1)) / gauges.columns; height: 58
                    activeFocusOnTab: true
                    Accessible.role: Accessible.Button
                    Accessible.name: modelData.name + ": " + reading.text
                    Accessible.onPressAction: welcome.home.open("hardware")
                    Keys.onReturnPressed: welcome.home.open("hardware")
                    Keys.onSpacePressed: welcome.home.open("hardware")
                    Text { text: gauge.modelData.name; color: gaugeTap.containsMouse || gauge.activeFocus ? SharedTheme.text : SharedTheme.muted; font.pixelSize: SharedTheme.fontSmall }
                    Text {
                        id: reading
                        y: 18
                        text: !gauge.known ? "—" : gauge.modelData.unit === "%" ? "%" + Math.round(gauge.modelData.value) : Math.round(gauge.modelData.value) + " °C"
                        color: SharedTheme.text; font.pixelSize: SharedTheme.fontHeading; font.weight: Font.Medium
                    }
                    Rectangle {
                        y: 50; width: parent.width; height: 3; radius: 1.5; color: SharedTheme.controlFirm
                        Rectangle {
                            width: parent.width * gauge.share; height: 3; radius: 1.5
                            color: gauge.share >= .9 ? SharedTheme.danger : gauge.share >= .75 ? SharedTheme.warning : SharedTheme.accent
                        }
                    }
                    MouseArea { id: gaugeTap; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: welcome.home.open("hardware") }
                }
            }
        }
        Flow {
            objectName: "homeStates"
            visible: welcome.height >= 420
            width: parent.width; spacing: 20; topPadding: 16
            Repeater {
                model: welcome.home.states
                delegate: Text {
                    id: stateText
                    required property var modelData
                    objectName: "homeState_" + modelData.name
                    readonly property bool lit: stateTap.containsMouse || activeFocus
                    textFormat: Text.PlainText
                    text: modelData.name + ": " + modelData.text
                    color: modelData.tone === "warning" ? SharedTheme.warning : modelData.tone === "accent" ? SharedTheme.accent : lit ? SharedTheme.text : modelData.tone === "off" ? SharedTheme.muted : SharedTheme.textSecondary
                    font.pixelSize: SharedTheme.fontSmall; font.underline: lit
                    activeFocusOnTab: true
                    Accessible.role: Accessible.Button; Accessible.name: text
                    Accessible.onPressAction: welcome.home.open(modelData.name)
                    Keys.onReturnPressed: welcome.home.open(modelData.name)
                    Keys.onSpacePressed: welcome.home.open(modelData.name)
                    MouseArea { id: stateTap; anchors { fill: parent; margins: -6 } hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: welcome.home.open(stateText.modelData.name) }
                }
            }
        }
        Item { width: 1; height: welcome.height < 420 ? 0 : 22 }
        Entry {
            objectName: "homeAlert"
            visible: !!welcome.alert.title
            label: welcome.alert.critical ? "Kritik uyarı" : "Uyarı"
            labelInk: welcome.alert.critical ? SharedTheme.danger : SharedTheme.warning
            title: welcome.alert.title || ""; note: welcome.alert.note || ""; action: "İncele"
            onPressed: welcome.home.open("alert")
        }
        Entry {
            objectName: "homeWork"
            visible: !!welcome.work.title
            label: "Sürüyor"; labelInk: SharedTheme.accent
            title: welcome.work.title || ""; note: welcome.work.note || ""; share: welcome.work.share === undefined ? -1 : welcome.work.share; action: "Göster"
            onPressed: welcome.home.open("work")
        }
        Entry {
            objectName: "homeChat"
            visible: !!welcome.chat.id
            label: "Son sohbet"
            title: welcome.chat.title || ""; titleQuiet: !!welcome.chat.hidden; note: welcome.chat.note || ""; action: "Sürdür"
            side: welcome.chat.hidden === "sharing" ? "" : welcome.chat.hidden ? "Başlığı göster" : "Başlığı gizle"
            onPressed: welcome.home.open("chat")
            onSidePressed: welcome.home.setChatTitleShown(!!welcome.chat.hidden)
        }
        Repeater {
            model: !welcome.quiet ? [] : [
                backend.screenSharingAllowed ? "Ekranımdaki hatayı açıkla" : "",
                "Bilgisayarım neden yavaş?",
                "Diskimde en çok yeri ne kaplıyor?",
                "Yarın sabah bana hatırlat: "
            ].filter(s => s)
            delegate: Entry {
                required property string modelData
                required property int index
                objectName: "homeOffer_" + index
                plain: true
                label: index === 0 ? "Örneğin" : ""
                title: modelData.trim().replace(/:$/, "…")
                onPressed: welcome.chosen(modelData)
            }
        }
        Rectangle { width: parent.width; height: 1; color: SharedTheme.border }
    }
}

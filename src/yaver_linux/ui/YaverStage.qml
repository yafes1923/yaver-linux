import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// The scene that takes the sphere's place while Yaver works: first the steps and the window it works in, then the answer
// as cards. Everything here comes from `backend.stage` (stage.py); nothing is invented for the look.
Item {
    id: stage
    required property var feed
    property var activity: null
    readonly property bool live: feed.scene === "live"
    readonly property bool wide: width >= 860
    readonly property bool hasWindow: !!(feed.window && feed.window.app)
    signal closeRequested()
    signal chatRequested()

    function toneInk(tone) {
        return tone === "danger" ? SharedTheme.danger : tone === "warning" ? SharedTheme.warning
            : tone === "success" ? SharedTheme.success : SharedTheme.stageText
    }

    // What was asked, and the way back to the sphere.
    RowLayout {
        id: head
        anchors { top: parent.top; left: parent.left; right: parent.right }
        height: 38
        spacing: 10
        Rectangle {
            id: pulse
            Layout.preferredWidth: 10; Layout.preferredHeight: 10
            radius: 5
            color: stage.activity && stage.live ? stage.activity.color : SharedTheme.success
            SequentialAnimation on opacity {
                running: stage.live && stage.visible && SharedTheme.motion > 0
                loops: Animation.Infinite
                NumberAnimation { to: 0.3; duration: 700; easing.type: Easing.InOutSine }
                NumberAnimation { to: 1; duration: 700; easing.type: Easing.InOutSine }
                onStopped: pulse.opacity = 1
            }
        }
        Text {
            objectName: "stageActivityLabel"
            text: stage.live ? (stage.activity ? stage.activity.label : "Çalışıyor") : "Yanıt"
            textFormat: Text.PlainText
            color: SharedTheme.stageText
            font.pixelSize: 13; font.weight: Font.DemiBold
        }
        Text {
            objectName: "stageProgress"
            visible: stage.live && text.length > 0 && stage.width >= 300
            readonly property var plan: stage.feed.planned ? stage.feed.progress : []
            readonly property int seconds: stage.feed.elapsedSeconds
            text: [plan.length > 0 ? plan.filter(s => s.status === "completed").length + " / " + plan.length + " adım" : "",
                   seconds < 3 ? "" : seconds < 60 ? seconds + " sn" : Math.floor(seconds / 60) + " dk " + seconds % 60 + " sn"].filter(Boolean).join(" · ")
            color: SharedTheme.stageMuted
            font.pixelSize: 13
        }
        Text {
            objectName: "stageQuestion"
            Layout.fillWidth: true
            visible: !stage.live || stage.width >= 420
            text: stage.feed.question
            textFormat: Text.PlainText
            color: SharedTheme.stageMuted
            font.pixelSize: 13
            elide: Text.ElideRight
            maximumLineCount: 1
        }
        ActionButton { objectName: "stageChatButton"; text: stage.width < 420 ? "Sohbet" : "Sohbette aç"; quiet: true; compact: true; onClicked: stage.chatRequested() }
        ActionButton { objectName: "stageCloseButton"; text: stage.width < 420 ? "" : "Kapat"; Accessible.name: "Kapat"; glyph: "close"; quiet: true; compact: true; hint: "Küreye dön (Esc); süren görev devam eder"; onClicked: stage.closeRequested() }
    }

    Flickable {
        id: view
        objectName: "stageView"
        anchors { top: head.bottom; topMargin: 10; left: parent.left; right: parent.right; bottom: parent.bottom }
        contentWidth: width
        contentHeight: stage.live ? liveScene.implicitHeight : answerScene.implicitHeight + 12
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: UiScrollBar {}

        // --- while it works
        GridLayout {
            id: liveScene
            visible: stage.live && !stage.feed.leaving
            width: view.width - 12
            columns: stage.wide && stage.hasWindow ? 2 : 1
            columnSpacing: 20; rowSpacing: 16

            ColumnLayout {
                Layout.alignment: stage.hasWindow ? Qt.AlignTop : Qt.AlignTop | Qt.AlignHCenter
                Layout.preferredWidth: stage.wide && stage.hasWindow ? 320 : 640
                Layout.maximumWidth: stage.wide && stage.hasWindow ? 340 : 720
                Layout.fillWidth: true
                spacing: 8
                Text {
                    visible: stage.feed.stepCount === 0
                    text: "Hazırlanıyor…"
                    color: SharedTheme.stageMuted
                    font.pixelSize: 15
                }
                Repeater {
                    id: stepRepeater
                    model: stage.feed.steps
                    delegate: StageReveal {
                        id: step
                        required property var modelData
                        required property int index
                        readonly property string st: String(modelData.state || "")
                        readonly property bool now: index === stepRepeater.count - 1 && stage.live
                        readonly property color ink: st === "done" ? SharedTheme.success : st === "failed" ? SharedTheme.danger
                            : st === "denied" ? SharedTheme.warning : now ? SharedTheme.stageAccent : SharedTheme.stageMuted
                        objectName: "stageStep"
                        Layout.fillWidth: true
                        implicitHeight: box.implicitHeight
                        // Only the last steps are followed; the earlier ones stay above, quieter.
                        opacity: shown * (now || index > stepRepeater.count - 5 ? 1 : 0.55)
                        Rectangle {
                            id: box
                            width: parent.width
                            implicitHeight: Math.max(46, words.implicitHeight + 20)
                            radius: 12
                            color: SharedTheme.stageCard
                            border.color: step.st === "running" || step.st === "done" && step.now || step.st === "failed"
                                ? Qt.rgba(step.ink.r, step.ink.g, step.ink.b, 0.6) : Qt.rgba(1, 1, 1, 0.07)
                            Behavior on border.color { ColorAnimation { duration: SharedTheme.motion * 2 } }
                            RowLayout {
                                anchors { fill: parent; leftMargin: 14; rightMargin: 14 }
                                spacing: 12
                                LineIcon {
                                    Layout.preferredWidth: 17; Layout.preferredHeight: 17
                                    kind: step.st === "done" ? "check" : step.st === "failed" ? "close" : step.st === "denied" ? "lock" : step.modelData.glyph
                                    ink: step.ink
                                }
                                ColumnLayout {
                                    id: words
                                    Layout.fillWidth: true
                                    spacing: 2
                                    Text {
                                        objectName: "stageStepTitle"
                                        Layout.fillWidth: true
                                        text: step.modelData.title
                                        textFormat: Text.PlainText
                                        color: SharedTheme.stageText
                                        font.pixelSize: 13; font.weight: step.now ? Font.DemiBold : Font.Normal
                                        wrapMode: Text.WordWrap; maximumLineCount: 3; elide: Text.ElideRight
                                    }
                                    Text {
                                        visible: text.length > 0
                                        Layout.fillWidth: true
                                        text: step.modelData.detail || ""
                                        textFormat: Text.PlainText
                                        color: step.ink
                                        font.pixelSize: 12
                                        wrapMode: Text.WordWrap; maximumLineCount: 2; elide: Text.ElideRight
                                    }
                                }
                                UiBusy { visible: step.st === "running"; running: visible && stage.visible; Layout.preferredWidth: 16; Layout.preferredHeight: 16 }
                                Text {
                                    visible: step.modelData.ms >= 100
                                    text: (step.modelData.ms / 1000).toFixed(1).replace(".", ",") + " sn"
                                    color: SharedTheme.stageMuted; font.pixelSize: 12
                                }
                            }
                        }
                    }
                }
            }
            Loader {
                Layout.fillWidth: true
                Layout.alignment: Qt.AlignTop
                active: stage.hasWindow && stage.live
                visible: active
                sourceComponent: StageReveal {
                    implicitHeight: liveWindow.implicitHeight
                    StageWindow { id: liveWindow; width: Math.min(parent.width, fitWidth); info: stage.feed.window; maxBody: Math.max(180, view.height - 60) }
                }
            }
        }

        // --- the answer
        ColumnLayout {
            id: answerScene
            visible: !stage.live || stage.feed.leaving
            width: Math.min(view.width - 12, 1120)
            x: Math.max(0, (view.width - 12 - width) / 2)
            spacing: 14
            Repeater {
                model: stage.feed.cards
                delegate: StageReveal {
                    id: card
                    required property var modelData
                    required property int index
                    readonly property string kind: String(modelData.kind || "")
                    objectName: "stageCard"
                    order: index
                    leaving: stage.feed.leaving
                    blurred: kind !== "window"
                    Layout.fillWidth: true
                    Layout.topMargin: kind === "section" && index > 0 ? 6 : 0
                    implicitHeight: content.item ? content.item.implicitHeight : 0
                    Loader {
                        id: content
                        width: parent.width
                        sourceComponent: card.kind === "headline" ? headlineCard : card.kind === "section" ? sectionCard
                            : card.kind === "tiles" ? tilesCard : card.kind === "window" ? windowCard
                            : card.kind === "files" ? filesCard : card.kind === "images" ? imagesCard : card.kind === "disks" ? disksCard
                            : card.kind === "sources" ? sourcesCard : card.kind === "more" ? moreCard : textCard
                    }
                    Component {
                        id: headlineCard
                        Text {
                            objectName: "stageHeadline"
                            text: card.modelData.text
                            textFormat: Text.PlainText
                            color: stage.toneInk(card.modelData.tone)
                            font.pixelSize: 22; font.weight: Font.DemiBold
                            wrapMode: Text.WordWrap
                            lineHeight: 1.15
                        }
                    }
                    Component {
                        id: sectionCard
                        RowLayout {
                            spacing: 10
                            Text {
                                text: card.modelData.title
                                textFormat: Text.PlainText
                                color: stage.toneInk(card.modelData.tone === "info" ? "" : card.modelData.tone)
                                font.pixelSize: 15; font.weight: Font.DemiBold
                            }
                            Text {
                                Layout.fillWidth: true
                                text: card.modelData.detail || ""
                                textFormat: Text.PlainText
                                color: SharedTheme.stageMuted; font.pixelSize: 12
                                elide: Text.ElideRight
                            }
                            Text { visible: text.length > 0; text: card.modelData.badge || ""; textFormat: Text.PlainText; color: SharedTheme.stageMuted; font.pixelSize: 12 }
                        }
                    }
                    Component {
                        id: tilesCard
                        GridLayout {
                            id: tiles
                            readonly property int count: card.modelData.tiles.length
                            readonly property bool large: card.modelData.tiles.every(t => t.title.length > 0 && t.value.length <= 22)
                            columns: Math.max(1, Math.min(count === 4 ? 2 : 3, count, Math.floor(card.width / 250)))
                            columnSpacing: 12; rowSpacing: 12
                            uniformCellWidths: true
                            Repeater {
                                model: card.modelData.tiles
                                delegate: StageReveal {
                                    id: cell
                                    required property var modelData
                                    required property int index
                                    order: card.index + index
                                    leaving: stage.feed.leaving
                                    blurred: false  // the whole group already comes out of the blur
                                    Layout.fillWidth: true
                                    Layout.fillHeight: true
                                    Layout.preferredWidth: 1
                                    implicitHeight: face.implicitHeight
                                    StageTile { id: face; anchors.fill: parent; info: cell.modelData; large: tiles.large }
                                }
                            }
                        }
                    }
                    Component {
                        id: windowCard
                        Item {
                            implicitHeight: shownWindow.implicitHeight
                            StageWindow {
                                id: shownWindow
                                anchors.horizontalCenter: parent.horizontalCenter
                                width: Math.min(parent.width, fitWidth)
                                info: card.modelData.window
                                maxBody: Math.max(240, view.height - 120)
                            }
                        }
                    }
                    Component { id: filesCard; FilePreviewCard { files: card.modelData.files } }
                    Component {
                        id: imagesCard
                        GridLayout {
                            columns: card.modelData.images.length > 1 && card.width > 620 ? 2 : 1
                            columnSpacing: 12; rowSpacing: 12
                            Repeater {
                                model: card.modelData.images
                                delegate: ImageCard {
                                    required property var modelData
                                    required property int index
                                    imageData: modelData
                                    galleryImages: card.modelData.images
                                    galleryIndex: index
                                }
                            }
                        }
                    }
                    Component {
                        id: disksCard
                        ColumnLayout {
                            spacing: 12
                            Repeater { model: card.modelData.disks; delegate: DiskCard { required property var modelData; diskData: modelData } }
                        }
                    }
                    Component {
                        id: sourcesCard
                        Flow {
                            spacing: 8
                            Repeater {
                                model: card.modelData.sources
                                delegate: ActionButton {
                                    required property var modelData
                                    objectName: "stageSource"
                                    width: Math.min(implicitWidth, 320)
                                    text: modelData.domain || modelData.title
                                    hint: modelData.title
                                    glyph: "globe"; quiet: true; compact: true
                                    onClicked: backend.openSource(modelData.url)
                                }
                            }
                        }
                    }
                    Component {
                        id: moreCard
                        ColumnLayout {
                            property bool open: false
                            spacing: 8
                            ActionButton { objectName: "stageMoreButton"; text: card.modelData.title; glyph: parent.open ? "down" : "right"; quiet: true; compact: true; onClicked: parent.open = !parent.open }
                            MessageBody { visible: parent.open; message: card.modelData.text }
                        }
                    }
                    Component {
                        id: textCard
                        MessageBody { message: card.modelData.text || ""; blocks: card.modelData.block ? [card.modelData.block] : null }
                    }
                }
            }
        }
    }
}

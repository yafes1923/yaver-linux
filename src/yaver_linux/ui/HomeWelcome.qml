import QtQuick

// The empty conversation. The sphere is one still frame of the desktop orb: it is redrawn only when its colour changes.
Item {
    id: welcome
    signal chosen(string text)
    signal goTo(string page)
    signal resumed(string chat)
    readonly property bool roomy: height >= 380
    readonly property color light: typeof backend !== "undefined" && backend.activity && backend.activity.state !== "idle" && backend.activity.state !== "mic_off"
        ? backend.activity.color : SharedTheme.accent
    // What matters at this moment comes first: a warning, then the chat left last. The rest is offered as before.
    readonly property var now: {
        const out = [], issues = (backend.automation ? backend.automation.guardianIssuesActive : null) || []
        const worst = issues.find(i => i.severity === "critical") || issues.find(i => i.severity === "high") || issues[0]
        if (worst) {
            const page = (worst.domain || "health") === "security" ? "security" : "health"
            out.push({ glyph: "alert", tone: worst.severity === "critical" ? "danger" : "warning", title: String(worst.short_title || worst.title_tr || "Dikkat isteyen bir durum var"),
                       note: issues.length > 1 ? "ve " + (issues.length - 1) + " uyarı daha · Aç" : "Ayrıntıyı aç", page: page })
        }
        const chat = backend.memory.ready ? backend.memory.conversations[0] : null
        if (chat) out.push({ glyph: "clock", title: chat.title, note: "Kaldığın yerden sürdür · " + backend.formatDateTime(chat.updated), chat: String(chat.id) })
        return out
    }
    readonly property var offers: now.concat(starters).slice(0, 4)
    function use(o) { o.page ? goTo(o.page) : o.chat ? resumed(o.chat) : chosen(o.text) }
    readonly property var starters: [
        { glyph: "screen", title: "Ekranımdakine bak", note: "Hatayı veya pencereyi açıklar", text: "Ekranımda ne olduğuna bak ve " },
        { glyph: "pulse", title: "Bilgisayarımı denetle", note: "Yavaşlığın nedenini ölçer", text: "Bilgisayarım neden yavaş? Ölçüp anlat." },
        { glyph: "layers", title: "Bir işi yaptır", note: "Uygulamayı açar ve kullanır", text: "Şu işi benim için yap: " },
        { glyph: "search", title: "Araştır", note: "Güncel kaynakları karşılaştırır", text: "Güncel kaynaklardan araştır: " }
    ]
    Column {
        anchors.centerIn: parent
        width: Math.min(620, parent.width - 24)
        spacing: welcome.roomy ? 22 : 12
        ShaderEffect {
            visible: welcome.roomy
            width: 116; height: 116
            anchors.horizontalCenter: parent.horizontalCenter
            fragmentShader: "shaders/yaver_status_orb.frag.qsb"
            property real time: 2.4
            property real energy: 0
            property real pulse: 0.25
            property real flow: 0.45
            property real calm: 0
            property real glyph: 0
            property color tint: welcome.light
        }
        Text {
            objectName: "welcomeTitle"
            width: parent.width; horizontalAlignment: Text.AlignHCenter
            text: "Ne yapalım?"
            color: SharedTheme.text; font.pixelSize: SharedTheme.fontDisplay; font.weight: Font.DemiBold
        }
        Grid {
            id: grid
            width: parent.width
            columns: width >= 460 ? 2 : 1
            spacing: 10
            Repeater {
                model: welcome.offers
                delegate: Rectangle {
                    id: starter
                    required property var modelData
                    required property int index
                    objectName: "starter_" + index
                    width: (grid.width - (grid.columns - 1) * grid.spacing) / grid.columns
                    height: 62; radius: SharedTheme.radius
                    color: tap.containsMouse || activeFocus ? SharedTheme.controlFirm : SharedTheme.controlSoft
                    border.width: activeFocus ? 1.5 : 0; border.color: SharedTheme.accent
                    activeFocusOnTab: true
                    Accessible.role: Accessible.Button
                    Accessible.name: modelData.title
                    Accessible.description: modelData.note + (modelData.text ? ". Yazı kutusunu doldurur, göndermez." : "")
                    Accessible.onPressAction: welcome.use(modelData)
                    Keys.onReturnPressed: welcome.use(modelData)
                    Keys.onSpacePressed: welcome.use(modelData)
                    LineIcon { x: 16; anchors.verticalCenter: parent.verticalCenter; width: 20; height: 20; kind: starter.modelData.glyph; ink: starter.modelData.tone === "danger" ? SharedTheme.danger : starter.modelData.tone ? SharedTheme.warning : SharedTheme.accent }
                    Column {
                        x: 50; width: parent.width - 62; anchors.verticalCenter: parent.verticalCenter; spacing: 3
                        Text { width: parent.width; elide: Text.ElideRight; text: starter.modelData.title; textFormat: Text.PlainText; color: SharedTheme.text; font.pixelSize: SharedTheme.fontBody; font.weight: Font.DemiBold }
                        Text { width: parent.width; elide: Text.ElideRight; text: starter.modelData.note; color: SharedTheme.muted; font.pixelSize: SharedTheme.fontSmall }
                    }
                    MouseArea { id: tap; anchors.fill: parent; hoverEnabled: true; cursorShape: Qt.PointingHandCursor; onClicked: welcome.use(starter.modelData) }
                }
            }
        }
    }
}

// Yaver durum küresinin görseli: küre + kısa Türkçe durum yazısı (pencere ve fare davranışı StatusOrb.qml'de).
import QtQuick

Item {
    id: root
    required property var orb

    readonly property string stateKey: orb.stateKey
    readonly property bool listening: stateKey === "listening"
    readonly property bool speaking: stateKey === "speaking"
    // Sürekli hareket yalnız bu durumlarda; bekleme ve mikrofon kapalı durumunda yeni kare çizilmez.
    readonly property bool animated: orb.shown && !orb.softHidden && !orb.reducedMotion
        && ["listening", "thinking", "processing", "approval", "speaking", "completed", "error"].indexOf(stateKey) >= 0
        && !(stateKey === "error" && orb.errorSettled)
    property real phase: 0
    property real pulse: 0
    property color tint: orb.color
    Behavior on tint { ColorAnimation { duration: 420; easing.type: Easing.InOutQuad } }

    // Kare hızı üst sınırı: dinleme/konuşma 30 FPS, diğer hareketli durumlar 20 FPS.
    Timer {
        interval: (root.listening || root.speaking) ? 33 : 50
        repeat: true
        running: root.animated
        property double last: 0
        onRunningChanged: last = Date.now()
        onTriggered: {
            var now = Date.now()
            var dt = Math.min(0.1, (now - last) / 1000.0)
            last = now
            root.phase += dt
            if (root.stateKey === "approval")
                root.pulse = 0.5 + 0.5 * Math.sin(root.phase * 2.0 * Math.PI / 1.6)      // 1,6 sn sakin nabız
            else if (root.stateKey === "error")
                root.pulse = 0.35 + 0.35 * Math.sin(root.phase * 2.0 * Math.PI / 2.2)    // hafif uyarı
            else if (root.stateKey === "completed")
                root.pulse = Math.max(0, 1.0 - orb.completedElapsed())                    // kısa parlama
            else
                root.pulse = 0
        }
    }
    onStateKeyChanged: {
        if (stateKey === "completed") pulse = 1
        else if (stateKey === "idle") pulse = 0.2                                         // sabit hafif parlama
        else if (["approval", "error"].indexOf(stateKey) < 0) pulse = 0
    }
    Component.onCompleted: if (stateKey === "idle") pulse = 0.2

    ShaderEffect {
        id: sphere
        objectName: "statusOrbSphere"
        width: orb.sphereItemPx
        height: width
        anchors.horizontalCenter: parent.horizontalCenter
        fragmentShader: "shaders/yaver_status_orb.frag.qsb"
        property real time: root.phase
        property real energy: root.listening ? Math.min(1, orb.inputLevel * 1.6)
                            : root.speaking ? Math.min(1, orb.outputLevel * 1.6) : 0
        property real pulse: root.pulse
        property real flow: ({ listening: 0.9, thinking: 0.45, processing: 1.25, approval: 0.35,
                               speaking: 1.0, completed: 0.6, error: 0.3 })[root.stateKey] || 0
        property real calm: root.stateKey === "mic_off" ? 1 : 0
        property real glyph: ({ idle: 0, listening: 1, speaking: 8, thinking: 2, processing: 3, approval: 4,
                                completed: 5, error: 6, mic_off: 7 })[root.stateKey] || 0
        property color tint: root.tint
    }

    Row {
        anchors.horizontalCenter: parent.horizontalCenter
        anchors.top: sphere.bottom
        anchors.topMargin: -Math.round(orb.sphereItemPx * 0.06)
        spacing: 4
        Rectangle {                                   // durum rengi noktası
            objectName: "statusOrbDot"
            width: Math.round(orb.labelPixelSize * 0.62); height: width; radius: width / 2
            anchors.verticalCenter: label.verticalCenter
            color: root.tint
            border.color: "#80000000"; border.width: 1
        }
        Text {
            id: label
            objectName: "statusOrbLabel"
            text: orb.label
            color: "#F8FAFC"
            style: Text.Outline
            styleColor: "#8C020617"
            font.pixelSize: orb.labelPixelSize
            font.weight: Font.DemiBold
            renderType: Text.NativeRendering
        }
    }
}

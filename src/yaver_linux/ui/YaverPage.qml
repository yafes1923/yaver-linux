import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

Item {
    id: yaverPage
    objectName: "yaverEnergyOrbPage"
    Theme { id: theme }

    property bool animate: true
    property bool fullscreenActive: false
    property bool showSubtitles: true
    readonly property string viewMode: (backend && backend.yaverViewMode === "orb") ? "orb" : "face"
    signal toggleFullscreenRequested()
    signal openVoiceSettingsRequested()
    signal openChatRequested()

    // While a request runs or its answer is shown, the stage takes the place of the sphere and the face (stage.py).
    readonly property var stageFeed: backend && backend.stage ? backend.stage : null
    readonly property bool approvalWaiting: !!(approvalLoader.item && approvalLoader.item.visible)
    readonly property bool stageOpen: (stageFeed !== null && stageFeed.active) || approvalWaiting
    readonly property bool engineBusy: !!(backend && backend.desktopEngineBusy)
    function pickTopic(key) {
        if (!backend || !backend.sendMessage) return
        var ready = key === "system" ? "Bilgisayarımın durumunu göster"
            : key === "security" ? "Bilgisayarımı güvenlik ve sorunlar açısından incele" : ""
        if (ready.length > 0 && !isBusy) backend.sendMessage(ready)
        else {  // a running task is not redirected by a tile; the words wait in the box
            stageComposer.text = ready.length > 0 ? ready : key === "web" ? "İnternette ara: " : key === "files" ? "Dosyalarımda bul: " : "Masaüstünde "
            stageComposer.forceActiveFocus()
            stageComposer.cursorPosition = stageComposer.text.length
        }
    }

    // Real assistant state mapping (zero fake states)
    readonly property string rawVoiceState: (backend && backend.voice) ? String(backend.voice.state || "idle") : "idle"
    readonly property bool micEnabled: (backend && backend.voice) ? Boolean(backend.voice.enabled) : false
    readonly property bool micActive: (backend && backend.voice) ? Boolean(backend.voice.microphoneActive) : false
    readonly property bool outputMuted: (backend && backend.voice) ? Boolean(backend.voice.outputMuted) : false
    readonly property bool streamMuted: (backend && backend.voice) ? Boolean(backend.voice.outputStreamMuted) : false
    readonly property bool isOutputSilent: !micEnabled || outputMuted || streamMuted
    readonly property bool isBusy: backend ? Boolean(backend.busy) : false
    readonly property string assistantState: {
        if (rawVoiceState === "error") return "error"
        // Yazılı sohbette ses kapalıyken de Yaver'in çalıştığı gösterilir; "muted" yalnız boşta.
        if (!micEnabled) return isBusy ? "thinking" : "muted"
        if (rawVoiceState === "speaking") return "speaking"
        if (rawVoiceState === "listening" || rawVoiceState === "relistening") return "listening"
        if (rawVoiceState === "thinking" || rawVoiceState === "transcribing" || rawVoiceState === "synthesizing" || isBusy) return "thinking"
        if (outputMuted || streamMuted) return "muted"
        return "idle"
    }

    // Real audio level (strictly bound to backend.voice input/output level — never faked)
    readonly property real realAudioLevel: {
        if (!backend || !backend.voice) return 0.0
        if (assistantState === "listening") return Math.max(0.0, Math.min(1.0, Number(backend.voice.inputLevel || 0)))
        if (assistantState === "speaking") return Math.max(0.0, Math.min(1.0, Number(backend.voice.outputLevel || 0)))
        return 0.0
    }
    property real smoothAudio: 0.0
    Behavior on smoothAudio { NumberAnimation { duration: 75; easing.type: Easing.OutQuad } }
    onRealAudioLevelChanged: smoothAudio = realAudioLevel

    // State color palette:
    // idle=sakin mavi, listening=turkuaz, thinking=mor, speaking=parlak mavi+beyaz, muted=kırmızı, error=amber
    // Working states come from the one activity source, so this page, the side bar and the desktop orb say the same.
    readonly property var activity: backend && backend.activity ? backend.activity : null
    readonly property bool telling: activity !== null && ["looking", "processing", "waiting", "approval"].indexOf(activity.state) >= 0
    readonly property color primaryColor: telling ? Qt.darker(activity.color, 1.25) : restingPrimary
    readonly property color secondaryColor: telling ? activity.color : restingSecondary
    readonly property color restingPrimary: {
        switch (assistantState) {
        case "listening": return "#14b8a6"
        case "thinking":  return "#8b5cf6"
        case "speaking":  return "#60a5fa"
        case "muted":     return "#ef4444"
        case "error":     return "#f59e0b"
        default:          return "#2563eb"
        }
    }
    readonly property color restingSecondary: {
        switch (assistantState) {
        case "listening": return "#2dd4bf"
        case "thinking":  return "#c084fc"
        case "speaking":  return "#f0f9ff"
        case "muted":     return "#fca5a5"
        case "error":     return "#fcd34d"
        default:          return "#38bdf8"
        }
    }
    readonly property string stateLabelTr: {
        switch (assistantState) {
        case "listening": return "Dinliyor"
        case "thinking":  return "Düşünüyor"
        case "speaking":  return "Konuşuyor"
        case "muted":     return !yaverPage.micEnabled ? "Mikrofon kapalı" : "Ses kapalı"
        case "error":     return "Hata"
        default:          return (backend && backend.voice && backend.voice.wakeWordListening)
                                 ? "Beklemede · 'Yaver uyan'"
                                 : "Beklemede"
        }
    }

    // Real live subtitle text (sanitized natural Turkish — zero jarvis-weather/JSON/Markdown)
    readonly property string subtitleText: {
        if (!backend) return ""
        if (assistantState === "listening" && backend.voice && backend.voice.transcript) {
            return String(backend.voice.transcript)
        }
        var msgs = backend.messages || []
        for (var i = msgs.length - 1; i >= 0; i--) {
            var m = msgs[i]
            if (m && m.role === "assistant") {
                var raw = ""
                if (yaverPage.isBusy && m.progressText && String(m.progressText).trim().length > 0) {
                    raw = String(m.progressText)
                } else if (m.text && String(m.text).trim().length > 0) {
                    raw = String(m.text)
                }
                if (raw.length > 0) {
                    if (backend.voice && backend.voice.cleanSubtitle) {
                        var cleaned = String(backend.voice.cleanSubtitle(raw) || "")
                        if (cleaned.length > 0) return cleaned
                    } else {
                        var clean = raw.replace(/```[\s\S]*?```/g, " ").replace(/\s+/g, " ").trim()
                        if (clean.length > 0) return clean.length > 220 ? clean.slice(0, 217) + "…" : clean
                    }
                }
            }
        }
        return ""
    }

    // Minimal real clock (updated only when page is visible)
    property string clockTime: ""
    property string clockDate: ""
    function updateClock() {
        var now = new Date()
        var hh = ("0" + now.getHours()).slice(-2)
        var mm = ("0" + now.getMinutes()).slice(-2)
        clockTime = hh + ":" + mm
        var months = ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"]
        clockDate = now.getDate() + " " + months[now.getMonth()] + " " + now.getFullYear()
    }
    Timer {
        interval: 10000
        running: yaverPage.visible
        repeat: true
        triggeredOnStart: true
        onTriggered: yaverPage.updateClock()
    }
    onVisibleChanged: {
        if (visible) {
            updateClock()
            if (backend && backend.refreshLiveWeather) backend.refreshLiveWeather()
            if (orbCanvas.visible) orbCanvas.requestPaint()
        }
    }

    // Deep black & midnight navy cinematic backdrop
    Rectangle {
        anchors.fill: parent
        radius: yaverPage.fullscreenActive ? 0 : 18
        clip: true
        gradient: Gradient {
            GradientStop { position: 0.0; color: theme.stageTop }
            GradientStop { position: 0.52; color: theme.stageMid }
            GradientStop { position: 1.0; color: theme.stageBottom }
        }
        border.width: yaverPage.fullscreenActive ? 0 : 1
        border.color: Qt.rgba(yaverPage.secondaryColor.r, yaverPage.secondaryColor.g, yaverPage.secondaryColor.b, 0.18)

        // Top minimal header: Clock + Real Weather + Fullscreen toggle
        RowLayout {
            id: topBar
            anchors.top: parent.top
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.margins: yaverPage.width < 900 ? 18 : 28
            spacing: 16

            Column {
                spacing: 2
                Text {
                    objectName: "yaverClockTime"
                    text: yaverPage.clockTime
                    color: "#f1f5f9"
                    font.pixelSize: yaverPage.width < 900 ? 22 : 28
                    font.weight: Font.Light
                    font.letterSpacing: 1.5
                }
                Text {
                    objectName: "yaverClockDate"
                    text: yaverPage.clockDate
                    color: "#94a3b8"
                    font.pixelSize: 11
                    font.letterSpacing: 0.6
                }
            }

            Item { Layout.fillWidth: true }

            // Persistent view switcher: Holografik Yüz | Enerji Küresi (never interrupts voice)
            Rectangle {
                id: viewSwitcher
                objectName: "yaverViewSwitcher"
                visible: !yaverPage.stageOpen
                height: 34
                width: viewSwitcherRow.implicitWidth + 8
                radius: 17
                color: theme.stagePanel
                border.color: Qt.rgba(yaverPage.secondaryColor.r, yaverPage.secondaryColor.g, yaverPage.secondaryColor.b, 0.28)
                border.width: 1

                RowLayout {
                    id: viewSwitcherRow
                    anchors.centerIn: parent
                    spacing: 4

                    Rectangle {
                        objectName: "yaverViewFaceBtn"
                        Accessible.role: Accessible.Button
                        Accessible.name: "Holografik Yüz"
                        Accessible.onPressAction: activate()
                        function activate() {
                            if (backend && backend.setYaverViewMode) backend.setYaverViewMode("face")
                        }
                        height: 26
                        implicitWidth: faceModeLbl.implicitWidth + 18
                        radius: 13
                        color: yaverPage.viewMode === "face" ? Qt.rgba(yaverPage.primaryColor.r, yaverPage.primaryColor.g, yaverPage.primaryColor.b, 0.35) : "transparent"
                        border.color: yaverPage.viewMode === "face" ? yaverPage.secondaryColor : "transparent"
                        border.width: yaverPage.viewMode === "face" ? 1 : 0
                        Text {
                            id: faceModeLbl
                            anchors.centerIn: parent
                            text: "Holografik Yüz"
                            color: yaverPage.viewMode === "face" ? "#f8fafc" : "#94a3b8"
                            font.pixelSize: 12
                            font.weight: yaverPage.viewMode === "face" ? Font.DemiBold : Font.Normal
                        }
                        ClickArea {
                            onClicked: parent.activate()
                        }
                    }

                    Rectangle {
                        objectName: "yaverViewOrbBtn"
                        Accessible.role: Accessible.Button
                        Accessible.name: "Enerji Küresi"
                        Accessible.onPressAction: activate()
                        function activate() {
                            if (backend && backend.setYaverViewMode) backend.setYaverViewMode("orb")
                        }
                        height: 26
                        implicitWidth: orbModeLbl.implicitWidth + 18
                        radius: 13
                        color: yaverPage.viewMode === "orb" ? Qt.rgba(yaverPage.primaryColor.r, yaverPage.primaryColor.g, yaverPage.primaryColor.b, 0.35) : "transparent"
                        border.color: yaverPage.viewMode === "orb" ? yaverPage.secondaryColor : "transparent"
                        border.width: yaverPage.viewMode === "orb" ? 1 : 0
                        Text {
                            id: orbModeLbl
                            anchors.centerIn: parent
                            text: "Enerji Küresi"
                            color: yaverPage.viewMode === "orb" ? "#f8fafc" : "#94a3b8"
                            font.pixelSize: 12
                            font.weight: yaverPage.viewMode === "orb" ? Font.DemiBold : Font.Normal
                        }
                        ClickArea {
                            onClicked: parent.activate()
                        }
                    }
                }
            }

            Item { Layout.fillWidth: true }

            // Real measured weather badge (only shows real data; never fake numbers)
            RowLayout {
                objectName: "yaverWeatherBadge"
                spacing: 8
                visible: Boolean(backend && backend.liveWeather && backend.liveWeather.available === true)
                Text {
                    text: {
                        var w = backend ? backend.liveWeather : null
                        if (!w || !w.available) return ""
                        var t = (w.temp_c !== undefined && w.temp_c !== null) ? (Math.round(Number(w.temp_c)) + "°C") : ""
                        var parts = []
                        if (w.location) parts.push(String(w.location))
                        if (t) parts.push(t)
                        if (w.condition_tr) parts.push(String(w.condition_tr))
                        return parts.join(" · ")
                    }
                    color: "#cbd5e1"
                    font.pixelSize: 13
                    font.weight: Font.Medium
                }
            }

            // Fullscreen toggle button
            Rectangle {
                objectName: "yaverFullscreenButton"
                width: 36; height: 36; radius: 18
                Accessible.role: Accessible.Button
                Accessible.name: yaverPage.fullscreenActive ? "Tam ekrandan çık" : "Tam ekran"
                Accessible.onPressAction: yaverPage.toggleFullscreenRequested()
                color: fsArea.containsMouse ? theme.stageButtonHover : theme.stageButtonQuiet
                border.color: theme.stageBorder
                LineIcon {
                    anchors.centerIn: parent
                    width: 16; height: 16
                    kind: yaverPage.fullscreenActive ? "close" : "screen"
                    ink: "#cbd5e1"
                }
                ClickArea {
                    id: fsArea
                    onClicked: yaverPage.toggleFullscreenRequested()
                }
                ToolTip.visible: fsArea.containsMouse
                ToolTip.text: yaverPage.fullscreenActive ? "Tam ekrandan çık (Esc)" : "Tam ekran"
            }
        }

        StageTopics {
            id: topicRow
            objectName: "stageTopics"
            anchors { top: topBar.bottom; topMargin: 14; horizontalCenter: parent.horizontalCenter }
            width: Math.min(parent.width - 48, 780)
            narrow: yaverPage.height < 720 || yaverPage.width < 700
            lit: yaverPage.stageFeed ? yaverPage.stageFeed.topics : []
            engaged: yaverPage.stageOpen
            onPicked: key => yaverPage.pickTopic(key)
        }

        Loader {
            id: approvalLoader
            objectName: "stageApprovals"
            anchors { top: topicRow.bottom; topMargin: active && item && item.visible ? 14 : 0; horizontalCenter: parent.horizontalCenter }
            width: Math.min(parent.width - 48, 860)
            height: item && item.visible ? Math.min(item.implicitHeight, yaverPage.height * 0.45) : 0
            active: !!(yaverPage.visible && backend && backend.actions && backend.desktopTasks && backend.packages)
            source: active ? "TaskActionCard.qml" : ""
        }

        Loader {
            id: stageLoader
            objectName: "yaverStageLoader"
            anchors { top: approvalLoader.bottom; topMargin: 14; bottom: mixerWarningBanner.top; bottomMargin: 12
                      left: parent.left; right: parent.right; leftMargin: yaverPage.width < 900 ? 20 : 36; rightMargin: yaverPage.width < 900 ? 20 : 36 }
            active: yaverPage.stageFeed !== null && yaverPage.stageFeed.active
            sourceComponent: YaverStage {
                feed: yaverPage.stageFeed
                activity: yaverPage.activity
                onCloseRequested: yaverPage.stageFeed.dismiss()
                onChatRequested: yaverPage.openChatRequested()
            }
        }

        // Center Stage: Left Audio Waves + 3D Energy Orb + Right Audio Waves
        Item {
            id: orbStage
            anchors.top: topicRow.bottom
            anchors.bottom: mixerWarningBanner.top
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.margins: 12

            // The sphere shrinks away when the stage opens and is not drawn while it is gone.
            opacity: yaverPage.stageOpen ? 0 : 1
            scale: yaverPage.stageOpen ? 0.7 : 1
            visible: opacity > 0.01
            Behavior on opacity { NumberAnimation { duration: theme.motion * 2; easing.type: Easing.InOutQuad } }
            Behavior on scale { NumberAnimation { duration: theme.motion * 2; easing.type: Easing.InOutQuad } }

            property real phase: 0.0
            property real animDt: 0.022

            // İkinci görünüm: GPU SceneGraph Holografik Yüz (gizliyken aktif değildir — kaynak temizlenir)
            Loader {
                id: faceLoader
                objectName: "yaverHolographicFaceLoader"
                anchors.fill: parent
                active: yaverPage.viewMode === "face" && orbStage.visible
                visible: active
                source: "HolographicFaceView.qml"
                onLoaded: {
                    if (!item) return
                    item.time = Qt.binding(function() { return orbStage.phase })
                    item.energy = Qt.binding(function() { return yaverPage.smoothAudio })
                    item.speaking = Qt.binding(function() { return yaverPage.assistantState === "speaking" ? 1.0 : 0.0 })
                    item.busy = Qt.binding(function() { return yaverPage.assistantState === "thinking" ? 1.0 : 0.0 })
                    item.listening = Qt.binding(function() { return yaverPage.assistantState === "listening" ? 1.0 : 0.0 })
                    item.muted = Qt.binding(function() { return yaverPage.assistantState === "muted" ? 1.0 : 0.0 })
                    item.c1 = Qt.binding(function() { return yaverPage.primaryColor })
                    item.c2 = Qt.binding(function() { return yaverPage.secondaryColor })
                }
            }

            // Birinci görünüm: GPU enerji küresi + yedek Canvas (yalnız viewMode === "orb" iken görünür)
            Item {
                id: orbViewContainer
                anchors.fill: parent
                visible: yaverPage.viewMode === "orb"

                ShaderEffect {
                    id: orbShader
                    objectName: "yaverEnergyOrbShader"
                    anchors.fill: parent
                    property real time: orbStage.phase
                    property real energy: yaverPage.smoothAudio
                    property real speaking: yaverPage.assistantState === "speaking" ? 1.0 : 0.0
                    property real busy: yaverPage.assistantState === "thinking" ? 1.0 : 0.0
                    property real bars: width < 640 ? 10 : 18
                    property real muted: yaverPage.assistantState === "muted" ? 1.0 : 0.0
                    property size res: Qt.size(width, height)
                    property color c1: yaverPage.primaryColor
                    property color c2: yaverPage.secondaryColor
                    Behavior on c1 { ColorAnimation { duration: 320 } }
                    Behavior on c2 { ColorAnimation { duration: 320 } }
                    fragmentShader: "shaders/yaver_orb.frag.qsb"
                    visible: status !== ShaderEffect.Error
                }

                // Yedek: gölgelendirici yüklenemezse (ör. desteklenmeyen grafik arka ucu) eski CPU Canvas çizimi.
                Canvas {
                    id: orbCanvas
                    objectName: "yaverEnergyOrbCanvas"
                    anchors.fill: parent
                    visible: orbShader.status === ShaderEffect.Error
                renderStrategy: Canvas.Threaded

                onPaint: {
                    if (!visible) return
                    var ctx = getContext("2d")
                    if (!ctx) return
                    ctx.reset()
                    var w = width, h = height
                    if (w < 40 || h < 40) return

                    var cx = w * 0.5
                    var cy = h * 0.48
                    var minDim = Math.min(w, h)
                    var energy = yaverPage.smoothAudio
                    var baseR = Math.min(minDim * 0.30, 175) * (1.0 + energy * 0.10)
                    var t = orbStage.phase
                    var c1 = yaverPage.primaryColor
                    var c2 = yaverPage.secondaryColor
                    var speaking = (yaverPage.assistantState === "speaking")

                    function rgba(col, a) {
                        return "rgba(" + Math.round(col.r * 255) + "," + Math.round(col.g * 255) + "," + Math.round(col.b * 255) + "," + a.toFixed(3) + ")"
                    }

                    // 1. Bilateral audio waveforms (left & right of orb) — driven strictly by realAudioLevel
                    var barCount = w < 640 ? 10 : 18
                    var barGap = w < 640 ? 7 : 9
                    var waveStart = baseR * 1.38
                    var maxWaveH = baseR * 0.72
                    if (cx - waveStart > barCount * barGap * 0.6) {
                        for (var side = -1; side <= 1; side += 2) {
                            for (var b = 0; b < barCount; b++) {
                                var frac = b / Math.max(1, barCount - 1)
                                var env = Math.sin((1.0 - frac) * Math.PI * 0.85 + 0.15)
                                // Zero fake waves when silent: energy == 0 -> tiny calm dot baseline
                                var amp = energy > 0.008
                                    ? (0.12 + energy * env * (0.65 + 0.35 * Math.abs(Math.sin(t * 4.5 + b * 0.75 * side))))
                                    : 0.025
                                var bh = Math.max(4, amp * maxWaveH)
                                var bx = cx + side * (waveStart + b * barGap)
                                var alpha = energy > 0.008 ? (0.35 + (1.0 - frac) * 0.60) : (0.14 + (1.0 - frac) * 0.16)
                                ctx.fillStyle = speaking && (b % 3 === 0) ? "rgba(240,249,255," + alpha.toFixed(3) + ")" : rgba(c2, alpha)
                                ctx.beginPath()
                                ctx.roundedRect(bx - 1.5, cy - bh * 0.5, 3, bh, 1.5, 1.5)
                                ctx.fill()
                            }
                        }
                    }

                    // 2. Volumetric outer aura
                    var aura = ctx.createRadialGradient(cx, cy, baseR * 0.25, cx, cy, baseR * 1.75)
                    aura.addColorStop(0.0, rgba(c2, 0.34 + energy * 0.22))
                    aura.addColorStop(0.45, rgba(c1, 0.16 + energy * 0.12))
                    aura.addColorStop(1.0, "rgba(0,0,0,0)")
                    ctx.fillStyle = aura
                    ctx.beginPath()
                    ctx.arc(cx, cy, baseR * 1.75, 0, Math.PI * 2)
                    ctx.fill()

                    // 3. Three tilted 3D orbital rings
                    var rings = [
                        { tilt: -0.38, sy: 0.36, scale: 1.28, speed: 1.0, lw: 1.6, alpha: 0.65 },
                        { tilt:  0.44, sy: 0.42, scale: 1.18, speed: -0.75, lw: 1.2, alpha: 0.48 },
                        { tilt:  1.12, sy: 0.30, scale: 1.35, speed: 0.55, lw: 1.0, alpha: 0.32 }
                    ]
                    for (var ri = 0; ri < rings.length; ri++) {
                        var rg = rings[ri]
                        ctx.save()
                        ctx.translate(cx, cy)
                        ctx.rotate(rg.tilt + Math.sin(t * 0.35 + ri) * 0.06)
                        ctx.scale(1.0, rg.sy)
                        ctx.beginPath()
                        ctx.arc(0, 0, baseR * rg.scale, 0, Math.PI * 2)
                        ctx.strokeStyle = rgba(c1, rg.alpha * 0.45)
                        ctx.lineWidth = rg.lw
                        ctx.stroke()

                        // Bright orbiting arc highlight
                        var a0 = t * rg.speed + ri * 2.1
                        ctx.beginPath()
                        ctx.arc(0, 0, baseR * rg.scale, a0, a0 + Math.PI * 0.55)
                        ctx.strokeStyle = speaking ? "rgba(240,249,255,0.88)" : rgba(c2, rg.alpha + 0.25)
                        ctx.lineWidth = rg.lw + 0.8
                        ctx.stroke()
                        ctx.restore()
                    }

                    // 4. 3D sphere body (Fresnel rim + dark glass core)
                    var sphere = ctx.createRadialGradient(
                        cx - baseR * 0.26, cy - baseR * 0.28, baseR * 0.08,
                        cx, cy, baseR
                    )
                    sphere.addColorStop(0.0, speaking ? "rgba(255,255,255,0.95)" : rgba(c2, 0.90))
                    sphere.addColorStop(0.32, rgba(c1, 0.68))
                    sphere.addColorStop(0.74, "rgba(8,18,44,0.86)")
                    sphere.addColorStop(0.95, rgba(c2, 0.52))
                    sphere.addColorStop(1.0, rgba(c1, 0.12))
                    ctx.fillStyle = sphere
                    ctx.beginPath()
                    ctx.arc(cx, cy, baseR, 0, Math.PI * 2)
                    ctx.fill()

                    // 5. 3D Fibonacci particle lattice rotating across the sphere
                    function project3d(px, py, pz) {
                        var xr = px * Math.cos(t) - pz * Math.sin(t)
                        var zr = px * Math.sin(t) + pz * Math.cos(t)
                        var yr = py * Math.cos(0.24) - zr * Math.sin(0.24)
                        var zz = py * Math.sin(0.24) + zr * Math.cos(0.24)
                        var persp = 2.6 / (2.6 - zz * 0.26)
                        return [cx + xr * baseR * 0.94 * persp, cy + yr * baseR * 0.94 * persp, zz]
                    }

                    var pCount = minDim < 400 ? 180 : 320
                    for (var i = 0; i < pCount; i++) {
                        var py = 1.0 - (i / (pCount - 1)) * 2.0
                        var pr = Math.sqrt(Math.max(0.0, 1.0 - py * py))
                        var phi = i * 2.399963229728653
                        var pt = project3d(Math.cos(phi) * pr, py, Math.sin(phi) * pr)
                        var depth = (pt[2] + 1.0) * 0.5
                        var pSize = (0.65 + depth * 1.65) * (1.0 + energy * 0.35)
                        ctx.fillStyle = (speaking && depth > 0.78)
                            ? "rgba(255,255,255," + (0.45 + depth * 0.52).toFixed(3) + ")"
                            : rgba(depth > 0.6 ? c2 : c1, 0.16 + depth * 0.74)
                        ctx.beginPath()
                        ctx.arc(pt[0], pt[1], pSize, 0, Math.PI * 2)
                        ctx.fill()
                    }

                    // 6. Floating fine ambient particles outside the orb
                    var floatCount = 22
                    for (var f = 0; f < floatCount; f++) {
                        var ang = f * 0.285 * Math.PI + t * (0.22 + (f % 3) * 0.08)
                        var dist = baseR * (1.16 + (f % 5) * 0.12 + Math.sin(t * 0.8 + f) * 0.04)
                        var fx = cx + Math.cos(ang) * dist
                        var fy = cy + Math.sin(ang) * dist * 0.78
                        var fa = 0.22 + 0.38 * (0.5 + 0.5 * Math.sin(t * 1.4 + f * 1.7))
                        ctx.fillStyle = rgba(c2, fa)
                        ctx.beginPath()
                        ctx.arc(fx, fy, 1.2 + (f % 3) * 0.55, 0, Math.PI * 2)
                        ctx.fill()
                    }

                    // 7. Glowing core pulse
                    var coreR = baseR * (0.28 + energy * 0.14 + Math.sin(t * 2.1) * 0.02)
                    var coreGrad = ctx.createRadialGradient(cx, cy, 0, cx, cy, coreR)
                    coreGrad.addColorStop(0.0, "rgba(255,255,255,0.92)")
                    coreGrad.addColorStop(0.45, rgba(c2, 0.65))
                    coreGrad.addColorStop(1.0, "rgba(0,0,0,0)")
                    ctx.fillStyle = coreGrad
                    ctx.beginPath()
                    ctx.arc(cx, cy, coreR, 0, Math.PI * 2)
                    ctx.fill()
                }
                onWidthChanged: if (visible) requestPaint()
                onHeightChanged: if (visible) requestPaint()
                onVisibleChanged: if (visible) requestPaint()
                }
            }

            // State indicator pill directly beneath the Energy Orb
            Row {
                anchors.horizontalCenter: parent.horizontalCenter
                anchors.bottom: parent.bottom
                anchors.bottomMargin: 6
                spacing: 8
                Rectangle {
                    width: 8; height: 8; radius: 4
                    anchors.verticalCenter: parent.verticalCenter
                    color: yaverPage.secondaryColor
                    Behavior on color { ColorAnimation { duration: 300 } }
                }
                Text {
                    objectName: "yaverStateLabel"
                    text: yaverPage.telling ? yaverPage.activity.label : yaverPage.stateLabelTr
                    textFormat: Text.PlainText
                    color: "#e2e8f0"
                    font.pixelSize: 13
                    font.weight: Font.Medium
                    font.letterSpacing: 0.6
                }
            }

            // Animation timer — strictly pauses when page is hidden or window minimized/inactive
            Timer {
                id: orbTimer
                // 60 frames only while something is happening: the resting motion is so slow that more frames
                // cannot be seen and only cost processor time.
                readonly property bool lively: ["speaking", "listening", "thinking"].indexOf(yaverPage.assistantState) >= 0
                interval: !backend ? 33 : backend.animationQuality === 0 ? 66 : backend.animationQuality === 2 && lively ? 16 : 33
                running: yaverPage.animate && yaverPage.visible && orbStage.visible && Qt.application.state === Qt.ApplicationActive
                repeat: true
                onTriggered: {
                    // Sakin, ağır akış: durumlar arasında küçük hız farkı; ses düzeyi hızı değil
                    // yalnız dalga/çene genliğini sürer (ses yokken konuşma hareketi oluşmaz).
                    var step = (yaverPage.assistantState === "thinking") ? 0.011
                             : (yaverPage.assistantState === "speaking") ? 0.009
                             : (yaverPage.assistantState === "listening") ? 0.008
                             : (yaverPage.assistantState === "muted") ? 0.0035
                             : 0.0065
                    step *= orbTimer.interval / 33  // the same speed at every frame rate
                    orbStage.phase += step
                    if (orbCanvas.visible) orbCanvas.requestPaint()
                }
            }
        }

        // Read-only KDE/WirePlumber output mute or voice error notice banner
        Rectangle {
            id: mixerWarningBanner
            objectName: "yaverOutputMixerWarning"
            readonly property string warningText: {
                if (!backend || !backend.voice) return ""
                if (yaverPage.assistantState === "error") {
                    return String(backend.voice.status || "Ses bağlantısında hata oluştu.")
                }
                if (yaverPage.micEnabled && backend.voice.outputStreamWarning) {
                    return String(backend.voice.outputStreamWarning)
                }
                return ""
            }
            visible: warningText.length > 0
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.bottom: subtitleContainer.top
            anchors.bottomMargin: visible ? 10 : 0
            width: Math.min(parent.width - 48, bannerRow.implicitWidth + 28)
            height: visible ? Math.max(36, bannerRow.implicitHeight + 14) : 0
            radius: 14
            color: "#1e1608"
            border.color: "#f59e0b"
            border.width: 1

            RowLayout {
                id: bannerRow
                anchors.centerIn: parent
                width: Math.min(yaverPage.width - 76, implicitWidth)
                spacing: 10
                Text {
                    objectName: "yaverOutputMixerWarningText"
                    Layout.fillWidth: true
                    text: mixerWarningBanner.warningText
                    textFormat: Text.PlainText
                    color: "#fde68a"
                    font.pixelSize: 12
                    wrapMode: Text.WordWrap
                    maximumLineCount: 2
                    elide: Text.ElideRight
                }
                Rectangle {
                    objectName: "yaverWarningActionBtn"
                    visible: !!(backend && backend.voice && (yaverPage.assistantState !== "error" || backend.voice.canRetry))
                    Accessible.role: Accessible.Button
                    Accessible.name: yaverPage.assistantState === "error" ? "Yeniden dene" : "Sesi Aç"
                    Accessible.onPressAction: activate()
                    function activate() {
                        if (!backend || !backend.voice) return
                        if (yaverPage.assistantState === "error" && backend.voice.retry) backend.voice.retry()
                        else if (backend.voice.unmuteSystemOutputStream) backend.voice.unmuteSystemOutputStream()
                    }
                    height: 24
                    implicitWidth: warnBtnLbl.implicitWidth + 16
                    radius: 12
                    color: "#451a03"
                    border.color: "#f59e0b"
                    Text {
                        id: warnBtnLbl
                        anchors.centerIn: parent
                        text: yaverPage.assistantState === "error" ? "Yeniden dene" : "Sesi Aç"
                        color: "#fef3c7"
                        font.pixelSize: 11
                        font.weight: Font.Medium
                    }
                    ClickArea {
                        onClicked: parent.activate()
                    }
                }
            }
        }

        // Optional live speech subtitle
        Item {
            id: subtitleContainer
            anchors.bottom: controlDock.top
            anchors.left: parent.left
            anchors.right: parent.right
            anchors.bottomMargin: 16
            readonly property bool wanted: yaverPage.showSubtitles && (!yaverPage.stageOpen || yaverPage.assistantState === "speaking"
                                                                     || yaverPage.assistantState === "listening")
            height: wanted && yaverPage.subtitleText.length > 0 ? Math.min(72, subtitleTextItem.implicitHeight + 16) : 0
            clip: true
            Behavior on height { NumberAnimation { duration: 180 } }

            Text {
                id: subtitleTextItem
                objectName: "yaverSubtitleText"
                anchors.centerIn: parent
                width: Math.min(parent.width - 64, 720)
                text: yaverPage.subtitleText
                textFormat: Text.PlainText
                color: "#e2e8f0"
                font.pixelSize: 14
                horizontalAlignment: Text.AlignHCenter
                wrapMode: Text.WordWrap
                maximumLineCount: 3
                elide: Text.ElideRight
            }
        }

        // Clean bottom floating control dock (Mic, Mute, Stop, Subtitles, Settings)
        Rectangle {
            id: controlDock
            objectName: "yaverControlDock"
            anchors.horizontalCenter: parent.horizontalCenter
            anchors.bottom: parent.bottom
            anchors.bottomMargin: yaverPage.width < 900 ? 18 : 26
            height: 58
            width: Math.min(parent.width - 36, 880)
            radius: 29
            color: theme.stagePanel
            border.color: Qt.rgba(yaverPage.secondaryColor.r, yaverPage.secondaryColor.g, yaverPage.secondaryColor.b, 0.28)

            RowLayout {
                id: dockRow
                anchors { fill: parent; leftMargin: 8; rightMargin: 14 }
                spacing: yaverPage.width < 900 ? 7 : 12

                // Primary Microphone Listen/Stop button
                Rectangle {
                    objectName: "yaverMicButton"
                    Accessible.role: Accessible.Button
                    Accessible.name: yaverPage.micActive ? "Dinlemeyi durdur" : "Mikrofonu başlat"
                    Accessible.onPressAction: activate()
                    function activate() {
                            if (!backend || !backend.voice) return
                            if (!backend.voice.enabled) backend.voice.setEnabled(true)
                            if (yaverPage.assistantState === "error" && backend.voice.canRetry && backend.voice.retry) {
                                backend.voice.retry()
                                return
                            }
                            if (backend.voice.active) backend.voice.stop("explicit_stop", "yaver_page")
                            else backend.voice.start(true)
                        }
                    width: 44; height: 44; radius: 22
                    color: yaverPage.micActive ? yaverPage.primaryColor : theme.stageMic
                    border.color: yaverPage.secondaryColor
                    border.width: yaverPage.micActive ? 2 : 1
                    LineIcon { anchors.centerIn: parent; width: 20; height: 20; kind: "mic"; ink: "#f8fafc" }
                    ClickArea {
                        id: micMouse
                        onClicked: parent.activate()
                    }
                    ToolTip.visible: micMouse.containsMouse
                    ToolTip.text: yaverPage.micActive ? "Dinlemeyi durdur" : "Mikrofonu başlat"
                }

                // A task can be written here too, without leaving the page
                TextField {
                    id: stageComposer
                    objectName: "stageComposer"
                    Layout.fillWidth: true
                    Layout.minimumWidth: 120
                    implicitHeight: 40
                    Accessible.name: "Yaver'e görev yaz"
                    placeholderText: yaverPage.isBusy && backend && backend.canRedirectTurn ? "Görevi yönlendir…" : "Yaver'e görev ver…"
                    placeholderTextColor: theme.stageMuted
                    color: theme.stageText
                    selectByMouse: true
                    font.pixelSize: 14
                    leftPadding: 14; rightPadding: 14
                    background: Rectangle {
                        radius: 20
                        color: theme.stageTop
                        border.width: stageComposer.activeFocus ? 1.5 : 1
                        border.color: stageComposer.activeFocus ? theme.stageAccent : theme.stageBorder
                    }
                    onAccepted: if (text.trim().length > 0 && backend && backend.sendMessage && backend.sendMessage(text)) text = ""
                }

                // Mute / Unmute real audio output toggle
                Rectangle {
                    objectName: "yaverMuteButton"
                    Accessible.role: Accessible.Button
                    Accessible.name: muteLbl.text
                    Accessible.onPressAction: activate()
                    function activate() {
                        if (!backend || !backend.voice) return
                        if (yaverPage.isOutputSilent) {
                            if (!yaverPage.micEnabled) backend.voice.setEnabled(true)
                            backend.voice.unmuteSystemOutputStream()
                        } else {
                            backend.voice.setOutputMuted(true)
                        }
                    }
                    height: 36; radius: 18
                    implicitWidth: muteLbl.implicitWidth + 24
                    color: yaverPage.isOutputSilent ? "#7f1d1d" : (muteMouse.containsMouse ? theme.stageButtonHover : theme.stageButton)
                    border.color: yaverPage.isOutputSilent ? "#ef4444" : theme.stageBorder
                    Text {
                        id: muteLbl
                        anchors.centerIn: parent
                        text: yaverPage.isOutputSilent ? "Sesi Aç" : "Sustur"
                        color: "#f1f5f9"
                        font.pixelSize: 12
                        font.weight: Font.Medium
                    }
                    ClickArea {
                        id: muteMouse
                        onClicked: parent.activate()
                    }
                }

                // Stop / Interrupt button
                Rectangle {
                    objectName: "yaverStopButton"
                    Accessible.role: Accessible.Button
                    Accessible.name: "Durdur"
                    Accessible.onPressAction: activate()
                    function activate() {
                            if (!backend) return
                            if (backend.voice) {
                                backend.voice.interruptSpeech()
                                if (backend.voice.active) backend.voice.stop("explicit_stop", "yaver_page")
                            }
                            if (backend.busy) { if (backend.voice && backend.voice.continuous) backend.cancelCurrentResponse(); else backend.cancelResponse() }
                            if (yaverPage.engineBusy && backend.stopDesktopEngine) backend.stopDesktopEngine()
                            if (backend.packages && backend.packages.busy && backend.packages.cancel) backend.packages.cancel()
                            if (backend.actions && backend.actions.busy && backend.actions.cancel) backend.actions.cancel()
                        }
                    height: 36; radius: 18
                    implicitWidth: stopLbl.implicitWidth + 24
                    color: stopMouse.containsMouse ? theme.stageButtonHover : theme.stageButton
                    border.color: theme.stageBorder
                    opacity: (yaverPage.isBusy || yaverPage.engineBusy || yaverPage.assistantState === "speaking" || yaverPage.micActive) ? 1.0 : 0.45
                    Text {
                        id: stopLbl
                        anchors.centerIn: parent
                        text: "Durdur"
                        color: "#f1f5f9"
                        font.pixelSize: 12
                        font.weight: Font.Medium
                    }
                    ClickArea {
                        id: stopMouse
                        onClicked: parent.activate()
                    }
                }

                // Live mid-task voice steering button (shown only while a multi-step task can be steered)
                Rectangle {
                    objectName: "yaverSteerButton"
                    visible: !!(backend && backend.canRedirectTurn)
                    Accessible.role: Accessible.Button
                    Accessible.name: "Yönlendir"
                    Accessible.onPressAction: activate()
                    function activate() {
                        if (!backend || !backend.voice) return
                        if (!backend.voice.enabled) backend.voice.setEnabled(true)
                        if (!backend.voice.active) backend.voice.start(true)
                    }
                    height: 36; radius: 18
                    implicitWidth: steerLbl.implicitWidth + 24
                    color: steerMouse.containsMouse ? theme.stageButtonHover : theme.stageSteer
                    border.color: yaverPage.secondaryColor
                    Text {
                        id: steerLbl
                        anchors.centerIn: parent
                        text: "Yönlendir"
                        color: "#f1f5f9"
                        font.pixelSize: 12
                        font.weight: Font.Medium
                    }
                    ClickArea {
                        id: steerMouse
                        onClicked: parent.activate()
                    }
                    ToolTip.visible: steerMouse.containsMouse
                    ToolTip.text: "Devam eden görevi sesle yönlendir"
                }

                // Subtitles toggle
                Rectangle {
                    objectName: "yaverSubtitlesButton"
                    Accessible.role: Accessible.Button
                    Accessible.name: yaverPage.showSubtitles ? "Altyazıyı gizle" : "Altyazıyı göster"
                    Accessible.onPressAction: activate()
                    function activate() { yaverPage.showSubtitles = !yaverPage.showSubtitles }
                    height: 36; radius: 18
                    implicitWidth: subLbl.implicitWidth + 24
                    color: yaverPage.showSubtitles ? theme.stageButtonOn : theme.stageButton
                    border.color: yaverPage.showSubtitles ? yaverPage.secondaryColor : theme.stageBorder
                    Text {
                        id: subLbl
                        anchors.centerIn: parent
                        text: "Altyazı"
                        color: "#f1f5f9"
                        font.pixelSize: 12
                    }
                    ClickArea {
                        onClicked: parent.activate()
                    }
                }

                // Settings shortcut
                Rectangle {
                    objectName: "yaverSettingsButton"
                    Accessible.role: Accessible.Button
                    Accessible.name: "Ses ayarları"
                    Accessible.onPressAction: activate()
                    function activate() { yaverPage.openVoiceSettingsRequested() }
                    width: 36; height: 36; radius: 18
                    color: setMouse.containsMouse ? theme.stageButtonHover : theme.stageButton
                    border.color: theme.stageBorder
                    LineIcon { anchors.centerIn: parent; width: 16; height: 16; kind: "settings"; ink: "#cbd5e1" }
                    ClickArea {
                        id: setMouse
                        onClicked: parent.activate()
                    }
                    ToolTip.visible: setMouse.containsMouse
                    ToolTip.text: "Ses ve uyandırma ayarları"
                }
            }
        }
    }

    // Esc exits fullscreen cleanly
    Shortcut {
        sequence: "Escape"
        enabled: yaverPage.visible && (yaverPage.fullscreenActive || (yaverPage.stageFeed !== null && yaverPage.stageFeed.active))
        onActivated: {
            if (yaverPage.stageFeed !== null && yaverPage.stageFeed.active) yaverPage.stageFeed.dismiss()
            else yaverPage.toggleFullscreenRequested()
        }
    }
}

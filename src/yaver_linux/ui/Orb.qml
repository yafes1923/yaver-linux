import QtQuick

Item {
    id: orb
    objectName: "jarvisOrb"
    Theme { id: theme }
    property bool running: true
    property bool busy: false
    property real phase: 0
    property string voiceState: "idle"
    property real inputLevel: 0
    property real outputLevel: 0
    property int quality: 1
    property bool errorFlash: false
    property real energy: voiceState === "listening" ? inputLevel : voiceState === "speaking" ? outputLevel : 0
    Behavior on energy { NumberAnimation { duration: 80 } }
    onEnergyChanged: if (painted) canvas.requestPaint()
    onVoiceStateChanged: { if (voiceState === "error") { errorFlash = true; errorTimer.restart() }; if (painted) canvas.requestPaint() }
    function withOpacity(color, opacity) {
        return Qt.rgba(color.r, color.g, color.b, opacity)
    }
    Connections {
        target: backend
        function onPreferencesChanged() { orb.repaint() }
    }
    Timer { id: errorTimer; interval: 1400; onTriggered: { orb.errorFlash = false; if (orb.painted) canvas.requestPaint() } }
    implicitWidth: 260
    implicitHeight: 260
    readonly property real radius: Math.min(width, height) * .41
    readonly property int dots: Math.max(2, Math.min(quality === 0 ? 350 : quality === 2 ? 850 : 700, Math.max(80, Math.floor(Math.min(width, height) * 2))))
    // Everything that does not turn is painted once. (A circle of latitude looks the same however far the sphere has turned.)
    // Painting all of it for every frame took two thirds of a processor core; now a frame only moves numbers to the GPU.
    Canvas {
        id: guides
        anchors.fill: parent
        opacity: Math.min(1, .92 + orb.energy * .28)
        scale: 1 + orb.energy * .1
        onPaint: {
            const ctx = getContext("2d")
            ctx.reset()
            const cx = width / 2, cy = height / 2, r = orb.radius, t = 0
            const dark = theme.obsidian
            const glow = ctx.createRadialGradient(cx, cy, r*.18, cx, cy, Math.min(width,height)*.50)
            if (dark) {
                glow.addColorStop(0, orb.withOpacity(theme.raised, .82))
                glow.addColorStop(.52, orb.withOpacity(theme.surface, .38))
                glow.addColorStop(1, orb.withOpacity(theme.surfaceAlt, 0))
            } else {
                glow.addColorStop(0, "rgba(10,191,235,0.23)")
                glow.addColorStop(.5, "rgba(12,167,214,0.10)")
                glow.addColorStop(1, "rgba(10,16,29,0)")
            }
            ctx.fillStyle = glow
            ctx.fillRect(0,0,width,height)
            // Orbital guides preserve original movement and character with rounder balance.
            ctx.save()
            ctx.translate(cx,cy)
            ctx.rotate(-.34)
            ctx.scale(1,.38)
            ctx.beginPath(); ctx.arc(0,0,r*1.22,0,Math.PI*2)
            ctx.strokeStyle = dark ? orb.withOpacity(theme.accent, .42) : "rgba(38,221,250,0.64)"
            ctx.lineWidth = 1.3; ctx.stroke()
            ctx.restore()
            function project(x,y,z) {
                const xr = x*Math.cos(t)-z*Math.sin(t)
                const zr = x*Math.sin(t)+z*Math.cos(t)
                const yr = y*Math.cos(.20)-zr*Math.sin(.20)
                const zz = y*Math.sin(.20)+zr*Math.cos(.20)
                const perspective = 2.8/(2.8-zz*.20)
                return [cx+xr*r*perspective,cy+yr*r*perspective,zz]
            }
            for (let latitude=-7; latitude<=7; latitude += Math.min(width,height)<100 ? 3 : 1) {
                const a=latitude*Math.PI/16
                ctx.beginPath()
                for(let j=0;j<=80;j++) {
                    const b=j*Math.PI*2/80
                    const p=project(Math.cos(a)*Math.cos(b),Math.sin(a),Math.cos(a)*Math.sin(b))
                    if(j===0) ctx.moveTo(p[0],p[1]); else ctx.lineTo(p[0],p[1])
                }
                ctx.strokeStyle = dark ? orb.withOpacity(theme.subtle, .12) : "rgba(31,176,209,0.09)"
                ctx.lineWidth=.65; ctx.stroke()
            }
        }
        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()
    }
    ShaderEffect {
        id: sphere
        objectName: "overviewOrbDots"
        anchors.fill: parent
        opacity: guides.opacity
        visible: !orb.painted
        property real phase: orb.phase % (2 * Math.PI)
        property real radius: orb.radius * (1 + orb.energy * .1)
        property real count: orb.dots
        property real dark: theme.obsidian ? 1 : 0
        property real alarm: orb.errorFlash ? 1 : 0
        property size res: Qt.size(width, height)
        property color nearInk: orb.errorFlash ? theme.danger : theme.accent
        property color farInk: orb.errorFlash ? theme.danger : theme.muted
        mesh: GridMesh { resolution: Qt.size(2 * orb.dots - 1, 1) }
        vertexShader: "shaders/overview_orb.vert.qsb"
        fragmentShader: "shaders/overview_orb.frag.qsb"
    }
    // Without a graphics driver there are no shaders: the same dots are painted as before.
    readonly property bool painted: GraphicsInfo.api === GraphicsInfo.Software || sphere.status === ShaderEffect.Error
    Canvas {
        id: canvas
        anchors.fill: parent
        opacity: guides.opacity
        visible: orb.painted
        onPaint: {
            const ctx = getContext("2d")
            ctx.reset()
            if (!orb.painted) return
            const cx = width / 2, cy = height / 2
            const r = orb.radius * (1 + orb.energy * .1)
            const t = orb.phase
            const dark = theme.obsidian
            function project(x,y,z) {
                const xr = x*Math.cos(t)-z*Math.sin(t)
                const zr = x*Math.sin(t)+z*Math.cos(t)
                const yr = y*Math.cos(.20)-zr*Math.sin(.20)
                const zz = y*Math.sin(.20)+zr*Math.cos(.20)
                const perspective = 2.8/(2.8-zz*.20)
                return [cx+xr*r*perspective,cy+yr*r*perspective,zz]
            }
            const count = orb.dots
            for(let i=0;i<count;i++) {
                const y=1-(i/(count-1))*2
                const radius=Math.sqrt(1-y*y)
                const phi=i*2.399963229728653
                const p=project(Math.cos(phi)*radius,y,Math.sin(phi)*radius)
                const depth=(p[2]+1)/2
                const size=(.5+depth*1.35)*Math.min(1,Math.max(.45,Math.min(width,height)/250))
                ctx.beginPath();ctx.arc(p[0],p[1],size,0,Math.PI*2)
                if (dark) {
                    const ink = orb.errorFlash ? theme.danger : depth > .72 ? theme.accent : theme.muted
                    ctx.fillStyle = orb.withOpacity(ink, .14 + depth * .76)
                } else {
                    ctx.fillStyle = "rgba("+Math.round((orb.errorFlash ? 170 : 14)+depth*45)+","+Math.round(176+depth*70)+","+Math.round(232+depth*23)+","+(.30+depth*.69)+")"
                }
                ctx.fill()
            }
        }
    }
    // The bright arc: drawn once, then turned within its tilted ellipse.
    Item {
        anchors.fill: parent
        opacity: guides.opacity
        scale: guides.scale
        rotation: .32 * 180 / Math.PI
        Item {
            anchors.fill: parent
            transform: Scale { origin.x: width / 2; origin.y: height / 2; yScale: .5 }
            Canvas {
                id: arc
                anchors.fill: parent
                rotation: orb.phase * 180 / Math.PI % 360
                onPaint: {
                    const ctx = getContext("2d")
                    ctx.reset()
                    ctx.beginPath(); ctx.arc(width / 2, height / 2, orb.radius * 1.14, 0, Math.PI * .72)
                    ctx.strokeStyle = theme.obsidian ? orb.withOpacity(theme.accentSoft, .56) : "rgba(119,246,223,0.65)"
                    ctx.lineWidth = 1.1; ctx.stroke()
                }
                onWidthChanged: requestPaint()
                onHeightChanged: requestPaint()
            }
        }
    }
    function repaint() { guides.requestPaint(); arc.requestPaint(); if (painted) canvas.requestPaint() }
    onPaintedChanged: repaint()
    Component.onCompleted: repaint()
    Timer {
        id: motion
        // 60 frames only while something is happening, as on the Yaver page
        readonly property bool lively: orb.busy || ["idle", "error", ""].indexOf(orb.voiceState) < 0
        interval: orb.quality === 0 ? 66 : orb.quality === 2 && lively ? 16 : 33
        running: orb.running && orb.visible && Qt.application.state === Qt.ApplicationActive
        repeat: true
        onTriggered: { orb.phase += (motion.interval / 33) * (orb.busy || orb.voiceState === "thinking" || orb.voiceState === "transcribing" ? .012 : .004 + orb.energy * .008); if (orb.painted) canvas.requestPaint() }
    }
}

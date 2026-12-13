import QtQuick

Item {
    id: root
    Theme { id: theme }
    property var samples: []
    property color strokeColor: theme.accent
    property color fillColor: Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.14)
    property string emptyText: "Veri bekleniyor"
    implicitHeight: 54
    implicitWidth: 200

    function validCount() {
        var list = root.samples || []
        var n = 0
        for (var i = 0; i < list.length; i++) {
            var v = list[i]
            if (typeof v === "number" && isFinite(v)) n++
        }
        return n
    }

    onSamplesChanged: canvas.requestPaint()
    onVisibleChanged: if (visible) canvas.requestPaint()

    Rectangle {
        anchors.fill: parent
        radius: 8
        color: theme.inputBg
        border.color: theme.borderSubtle
    }

    Canvas {
        id: canvas
        anchors.fill: parent
        anchors.margins: 4
        visible: root.validCount() >= 2
        onWidthChanged: requestPaint()
        onHeightChanged: requestPaint()
        onPaint: {
            var ctx = getContext("2d")
            ctx.reset()
            var list = root.samples || []
            if (list.length < 2 || width < 4 || height < 4) return

            ctx.strokeStyle = "rgba(154, 154, 162, 0.16)"
            ctx.lineWidth = 1
            ctx.beginPath()
            ctx.moveTo(0, height * 0.5)
            ctx.lineTo(width, height * 0.5)
            ctx.stroke()

            var step = width / Math.max(1, list.length - 1)
            var segments = []
            var current = []
            for (var i = 0; i < list.length; i++) {
                var v = list[i]
                if (typeof v === "number" && isFinite(v)) {
                    var clamped = Math.max(0, Math.min(100, v))
                    var x = i * step
                    var y = height - (clamped / 100.0) * (height - 4) - 2
                    current.push([x, y])
                } else if (current.length > 0) {
                    segments.push(current)
                    current = []
                }
            }
            if (current.length > 0) segments.push(current)

            for (var s = 0; s < segments.length; s++) {
                var pts = segments[s]
                if (pts.length < 2) continue
                ctx.beginPath()
                ctx.moveTo(pts[0][0], height)
                for (var p = 0; p < pts.length; p++) ctx.lineTo(pts[p][0], pts[p][1])
                ctx.lineTo(pts[pts.length - 1][0], height)
                ctx.closePath()
                ctx.fillStyle = root.fillColor
                ctx.fill()

                ctx.beginPath()
                ctx.moveTo(pts[0][0], pts[0][1])
                for (var q = 1; q < pts.length; q++) ctx.lineTo(pts[q][0], pts[q][1])
                ctx.strokeStyle = root.strokeColor
                ctx.lineWidth = 1.8
                ctx.stroke()
            }
        }
    }

    Text {
        anchors.centerIn: parent
        visible: root.validCount() < 2
        text: root.emptyText
        textFormat: Text.PlainText
        color: theme.subtle
        font.pixelSize: 11
    }
}

import QtQuick
import QtQuick.Layouts

Rectangle {
    id: card
    objectName: "chartCard"
    Theme { id: theme }
    required property var chartData

    readonly property string chartType: (chartData && chartData.chartType) ? String(chartData.chartType) : "bar"
    readonly property string title: (chartData && chartData.title) ? String(chartData.title) : "Veri Grafiği"
    readonly property string subtitle: (chartData && chartData.subtitle) ? String(chartData.subtitle) : ""
    readonly property var items: (chartData && chartData.items) ? chartData.items : []

    Layout.fillWidth: true
    implicitHeight: col.implicitHeight + 24
    radius: theme.radius
    color: theme.surfaceAlt
    border.color: theme.border

    ColumnLayout {
        id: col
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: 12
        spacing: 10

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                Text {
                    Layout.fillWidth: true
                    text: card.title
                    textFormat: Text.PlainText
                    color: theme.text
                    font.pixelSize: 14
                    font.weight: Font.DemiBold
                    wrapMode: Text.WordWrap
                }
                Text {
                    visible: card.subtitle.length > 0
                    Layout.fillWidth: true
                    text: card.subtitle
                    textFormat: Text.PlainText
                    color: theme.muted
                    font.pixelSize: 11
                    wrapMode: Text.WordWrap
                }
            }
            Rectangle {
                radius: 6
                color: theme.raised
                border.color: theme.accentBorder
                implicitWidth: badgeText.implicitWidth + 12
                implicitHeight: 22
                Text {
                    id: badgeText
                    anchors.centerIn: parent
                    text: card.chartType === "line" ? "Çizgi Grafik"
                        : (card.chartType === "pie" || card.chartType === "donut") ? "Dağılım"
                        : card.chartType === "progress" ? "Karşılaştırma" : "Sütun Grafik"
                    textFormat: Text.PlainText
                    color: theme.accentSoft
                    font.pixelSize: 10
                    font.weight: Font.Medium
                }
            }
        }

        // 1. Horizontal bar / Bar / Progress chart (crisp declarative QML, HiDPI sharp, tiny RAM)
        ColumnLayout {
            visible: card.chartType === "bar" || card.chartType === "horizontal_bar" || card.chartType === "progress"
            Layout.fillWidth: true
            spacing: 8
            Repeater {
                model: card.items
                delegate: ColumnLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    spacing: 3
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        Text {
                            Layout.fillWidth: true
                            text: modelData.label || ""
                            textFormat: Text.PlainText
                            elide: Text.ElideRight
                            color: theme.text
                            font.pixelSize: 12
                            font.weight: Font.Medium
                        }
                        Text {
                            text: modelData.displayValue || String(modelData.value)
                            textFormat: Text.PlainText
                            color: modelData.value < 0 ? theme.danger : theme.accentSoft
                            font.family: "monospace"
                            font.pixelSize: 12
                            font.weight: Font.DemiBold
                        }
                    }
                    Rectangle {
                        Layout.fillWidth: true
                        height: card.chartType === "progress" ? 10 : 14
                        radius: height / 2
                        color: theme.inputBg
                        border.color: theme.borderSubtle
                        clip: true
                        Rectangle {
                            height: parent.height
                            radius: parent.radius
                            width: Math.max(4, Math.round(parent.width * Math.max(0, Math.min(1, Number(modelData.ratio || 0)))))
                            color: modelData.value < 0 ? theme.danger : (modelData.color || theme.accent)
                        }
                    }
                    Text {
                        visible: (modelData.note || "").length > 0
                        Layout.fillWidth: true
                        text: modelData.note || ""
                        textFormat: Text.PlainText
                        color: theme.subtle
                        font.pixelSize: 10
                        wrapMode: Text.WordWrap
                    }
                }
            }
        }

        // 2. Line chart (lightweight QML Canvas)
        Item {
            visible: card.chartType === "line" && card.items.length > 0
            Layout.fillWidth: true
            implicitHeight: 176
            Canvas {
                id: lineCanvas
                anchors.fill: parent
                onPaint: {
                    var ctx = getContext("2d")
                    ctx.clearRect(0, 0, width, height)
                    var pts = card.items || []
                    if (pts.length === 0) return
                    var padL = 14, padR = 14, padT = 20, padB = 30
                    var gw = Math.max(20, width - padL - padR)
                    var gh = Math.max(20, height - padT - padB)
                    var minV = pts[0].value, maxV = pts[0].value
                    for (var i = 1; i < pts.length; i++) {
                        if (pts[i].value < minV) minV = pts[i].value
                        if (pts[i].value > maxV) maxV = pts[i].value
                    }
                    if (minV > 0) minV = 0
                    var span = Math.max(1e-6, maxV - minV)

                    // Subtle horizontal grid lines
                    ctx.strokeStyle = String(theme.chartGrid)
                    ctx.lineWidth = 1
                    for (var g = 0; g <= 3; g++) {
                        var gy = padT + (gh * g / 3)
                        ctx.beginPath(); ctx.moveTo(padL, gy); ctx.lineTo(padL + gw, gy); ctx.stroke()
                    }

                    // Polyline
                    ctx.strokeStyle = String(theme.chartLine)
                    ctx.lineWidth = 2.5
                    ctx.beginPath()
                    for (var j = 0; j < pts.length; j++) {
                        var px = pts.length === 1 ? padL + gw / 2 : padL + (gw * j / (pts.length - 1))
                        var py = padT + gh - ((pts[j].value - minV) / span) * gh
                        if (j === 0) ctx.moveTo(px, py)
                        else ctx.lineTo(px, py)
                    }
                    ctx.stroke()

                    // Data points + labels
                    ctx.font = "11px 'Noto Sans'"
                    ctx.textAlign = "center"
                    for (var k = 0; k < pts.length; k++) {
                        var dx = pts.length === 1 ? padL + gw / 2 : padL + (gw * k / (pts.length - 1))
                        var dy = padT + gh - ((pts[k].value - minV) / span) * gh
                        ctx.fillStyle = pts[k].color || String(theme.chartLine)
                        ctx.beginPath(); ctx.arc(dx, dy, 4.2, 0, Math.PI * 2); ctx.fill()
                        ctx.fillStyle = String(theme.text)
                        ctx.fillText(pts[k].displayValue || String(pts[k].value), dx, Math.max(12, dy - 8))
                        ctx.fillStyle = String(theme.muted)
                        var lbl = String(pts[k].label || "")
                        if (lbl.length > 10) lbl = lbl.slice(0, 9) + "…"
                        ctx.fillText(lbl, dx, height - 8)
                    }
                }
                Connections {
                    target: card
                    function onChartDataChanged() { lineCanvas.requestPaint() }
                }
                onWidthChanged: requestPaint()
                onHeightChanged: requestPaint()
            }
        }

        // 3. Pie / Donut chart + Legend
        RowLayout {
            visible: (card.chartType === "pie" || card.chartType === "donut") && card.items.length > 0
            Layout.fillWidth: true
            spacing: 16
            Canvas {
                id: pieCanvas
                Layout.preferredWidth: 136
                Layout.preferredHeight: 136
                onPaint: {
                    var ctx = getContext("2d")
                    ctx.clearRect(0, 0, width, height)
                    var pts = card.items || []
                    var total = 0
                    for (var i = 0; i < pts.length; i++) total += Math.max(0, Number(pts[i].value || 0))
                    if (total <= 0) return
                    var cx = width / 2, cy = height / 2, r = Math.min(cx, cy) - 6
                    var angle = -Math.PI / 2
                    for (var j = 0; j < pts.length; j++) {
                        var v = Math.max(0, Number(pts[j].value || 0))
                        var slice = (v / total) * Math.PI * 2
                        ctx.beginPath()
                        ctx.moveTo(cx, cy)
                        ctx.arc(cx, cy, r, angle, angle + slice)
                        ctx.closePath()
                        ctx.fillStyle = pts[j].color || String(theme.chartLine)
                        ctx.fill()
                        angle += slice
                    }
                    if (card.chartType === "donut") {
                        ctx.beginPath()
                        ctx.arc(cx, cy, r * 0.54, 0, Math.PI * 2)
                        ctx.fillStyle = String(theme.surfaceAlt)
                        ctx.fill()
                    }
                }
                Connections {
                    target: card
                    function onChartDataChanged() { pieCanvas.requestPaint() }
                }
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 6
                Repeater {
                    model: card.items
                    delegate: RowLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        spacing: 8
                        Rectangle { width: 10; height: 10; radius: 3; color: modelData.color || theme.accent }
                        Text {
                            Layout.fillWidth: true
                            text: modelData.label || ""
                            textFormat: Text.PlainText
                            elide: Text.ElideRight
                            color: theme.text
                            font.pixelSize: 12
                        }
                        Text {
                            text: (modelData.displayValue || String(modelData.value)) + " (%" + String(modelData.sharePct || 0) + ")"
                            textFormat: Text.PlainText
                            color: theme.muted
                            font.family: "monospace"
                            font.pixelSize: 11
                        }
                    }
                }
            }
        }
    }
}

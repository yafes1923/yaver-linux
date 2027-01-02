import QtQuick
import QtQuick.Layouts

// Honest, real-data task progress strip.
// NEVER displays fabricated percentages or guessed ETAs:
// - Shows step ratio and progress bar ONLY for a real plan (`planned` and `steps.length > 0`).
// - Shows elapsed duration ONLY when caller supplies real measured seconds (`elapsedSeconds >= 0`).
Rectangle {
    id: strip
    objectName: "taskProgressStrip"
    Theme { id: theme }

    property bool active: false
    property string statusText: ""
    // [{ title, status }]; status: completed, in_progress, pending, failed, denied, blocked, skipped, or "" when no result was reported
    property var steps: []
    property bool planned: true  // false: the steps so far; how many will follow is not known, so no ratio and no bar
    property int elapsedSeconds: -1
    property bool cancellable: false
    property bool expandedSteps: false
    signal cancelRequested()

    readonly property int totalSteps: (steps && steps.length) ? steps.length : 0
    readonly property int completedSteps: {
        var c = 0
        var arr = steps || []
        for (var i = 0; i < arr.length; i++) {
            if (arr[i] && String(arr[i].status || "") === "completed") c += 1
        }
        return c
    }
    readonly property real stepRatio: totalSteps > 0 ? Math.max(0, Math.min(1, completedSteps / totalSteps)) : 0
    readonly property string elapsedLabel: {
        if (elapsedSeconds < 0) return ""
        var s = Math.floor(elapsedSeconds)
        if (s < 60) return s + " sn"
        var m = Math.floor(s / 60)
        var rem = s % 60
        return m + " dk " + rem + " sn"
    }

    function sanitizeStatusText(raw) {
        var txt = String(raw || "").trim()
        if (!txt) return ""
        var lower = txt.replace(/İ/g, "i").replace(/I/g, "ı").toLowerCase().replace(/i\u0307/g, "i")
        // Convert internal completion/criteria loop diagnostics into plain natural Turkish
        if (lower.indexOf("eksik kriter") >= 0
                || lower.indexOf("kriter tamamlan") >= 0
                || lower.indexOf("completion round") >= 0
                || lower.indexOf("continuation") >= 0) {
            return "Eksik adımlar tamamlanıyor…"
        }
        // Convert mechanical boilerplate / leaked ACP tags into calm natural Turkish
        if (lower === "işlem gerçekleştiriliyor" || lower === "işlem gerçekleştiriliyor..." || lower === "işlem gerçekleştiriliyor…") {
            return "Kontrol ediliyor…"
        }
        // Strip trailing/inline technical retry/turn counters like "· 1/3...", "(2/3)", "tur 2/3", "deneme 1/3"
        var cleaned = txt
            .replace(/\s*\(ACP\)\s*/gi, " ")
            .replace(/^çalıştırılıyor\s*:\s*/i, "")
            .replace(/\s*[·•\-–—|]\s*(?:tur|deneme|aşama|round|attempt|retry)?\s*\d+\s*\/\s*\d+\s*\.{0,3}\s*$/i, "")
            .replace(/\s*\(\s*(?:tur|deneme|aşama|round|attempt|retry)?\s*\d+\s*\/\s*\d+\s*\)\s*/gi, " ")
            .replace(/\b(?:tur|deneme|round|attempt|retry)\s*\d+\s*\/\s*\d+\b/gi, "")
            .replace(/^\s*\d+\s*\/\s*\d+\s*\.{0,3}\s*$/i, "")
            .replace(/\s{2,}/g, " ")
            .replace(/\s*[·•\-–—]\s*$/, "")
            .trim()
        if (!cleaned || cleaned === "..." || cleaned === "…") {
            return "Hazırlanıyor…"
        }
        return cleaned
    }

    readonly property string displayStatusText: {
        var cleaned = sanitizeStatusText(statusText)
        if (cleaned.length > 0) return cleaned
        return active ? "Kontrol ediliyor…" : ""
    }

    // Visible ONLY while the task is actively running (prevents lingering or duplicate bars after completion)
    visible: active
    Layout.fillWidth: true
    implicitHeight: visible ? (mainCol.implicitHeight + 18) : 0
    radius: theme.radiusControl
    color: theme.surfaceAlt
    border.color: active ? theme.accentBorder : theme.border

    ColumnLayout {
        id: mainCol
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: 9
        spacing: 7

        GridLayout {
            Layout.fillWidth: true
            columns: strip.width < 480 ? 1 : 2  // narrow: the numbers and the buttons go below the words
            columnSpacing: 8; rowSpacing: 6

            RowLayout {
                Layout.fillWidth: true
                spacing: 8

                UiBusy {
                    visible: strip.active
                    running: strip.active && strip.visible
                    Layout.preferredWidth: 18
                    Layout.preferredHeight: 18
                }

                Text {
                    objectName: "taskProgressStatusText"
                    Layout.fillWidth: true
                    text: strip.displayStatusText
                    textFormat: Text.PlainText
                    color: theme.text
                    font.pixelSize: 12
                    font.weight: Font.Medium
                    wrapMode: Text.WordWrap
                }
            }
            Flow {
                Layout.fillWidth: strip.width < 480
                spacing: 8
                Text {
                    objectName: "taskProgressStepCount"
                    visible: strip.totalSteps > 0
                    height: 24; verticalAlignment: Text.AlignVCenter
                    text: strip.planned ? strip.completedSteps + " / " + strip.totalSteps + " adım" : strip.totalSteps + ". adım"
                    textFormat: Text.PlainText
                    color: theme.accentSoft
                    font.family: "monospace"
                    font.pixelSize: 12
                    font.weight: Font.DemiBold
                }

                Text {
                    objectName: "taskProgressElapsed"
                    visible: strip.elapsedLabel.length > 0
                    height: 24; verticalAlignment: Text.AlignVCenter
                    text: strip.elapsedLabel
                    textFormat: Text.PlainText
                    color: theme.subtle
                    font.family: "monospace"
                    font.pixelSize: 12
                }

                ActionButton {
                    visible: strip.totalSteps > 0
                    text: strip.expandedSteps ? "Gizle" : "Adımlar"
                    compact: true; quiet: true
                    implicitHeight: 24
                    onClicked: strip.expandedSteps = !strip.expandedSteps
                }

                ActionButton {
                    objectName: "taskProgressCancelButton"
                    visible: strip.active && strip.cancellable
                    text: "Durdur"
                    tone: "danger"
                    compact: true
                    implicitHeight: 24
                    onClicked: strip.cancelRequested()
                }
            }
        }

        // Honest deterministic step bar (ONLY shown when real steps exist)
        Rectangle {
            objectName: "taskProgressBarTrack"
            visible: strip.planned && strip.totalSteps > 0
            Layout.fillWidth: true
            height: 6
            radius: 3
            color: theme.inputBg
            border.color: theme.borderSubtle
            clip: true
            Rectangle {
                height: parent.height
                radius: parent.radius
                width: Math.round(parent.width * strip.stepRatio)
                color: strip.completedSteps >= strip.totalSteps ? theme.success : theme.accent
                Behavior on width { NumberAnimation { duration: theme.motion } }
            }
        }

        // Real step checklist (collapsible)
        ColumnLayout {
            visible: strip.totalSteps > 0 && strip.expandedSteps
            Layout.fillWidth: true
            spacing: 4
            Repeater {
                model: strip.steps
                delegate: RowLayout {
                    required property var modelData
                    readonly property string st: String((modelData && modelData.status) || "")
                    Layout.fillWidth: true
                    spacing: 8
                    Rectangle {
                        width: 8; height: 8; radius: 4
                        color: st === "completed" ? theme.success
                            : st === "in_progress" ? theme.accent
                            : st === "failed" ? theme.danger
                            : st === "denied" || st === "blocked" ? theme.warning : theme.borderStrong
                    }
                    Text {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        text: String((modelData && modelData.title) || "")
                        textFormat: Text.PlainText
                        color: st === "completed" ? theme.muted : theme.text
                        font.pixelSize: 12
                        font.weight: st === "in_progress" ? Font.DemiBold : Font.Normal
                        wrapMode: Text.WordWrap
                    }
                    Text {
                        text: st === "completed" ? "Tamamlandı"
                            : st === "in_progress" ? "Çalışıyor"
                            : st === "failed" ? "Başarısız"
                            : st === "denied" ? "Onaylanmadı"
                            : st === "blocked" ? "Engellendi"
                            : st === "skipped" ? "Atlandı"
                            : st === "pending" ? "Bekliyor" : ""
                        textFormat: Text.PlainText
                        color: st === "completed" ? theme.success
                            : st === "in_progress" ? theme.accentSoft
                            : st === "failed" ? theme.danger
                            : st === "denied" || st === "blocked" ? theme.warning : theme.subtle
                        font.pixelSize: 12
                    }
                }
            }
        }
    }
}

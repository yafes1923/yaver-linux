import QtQuick
import QtQuick.Effects

// How everything comes onto the stage: one after the other, out of a soft blur, a little from below.
// It leaves faster than it comes. With reduced motion it is simply there.
Item {
    id: reveal
    property int order: 0
    property bool leaving: false
    property bool blurred: true
    property real shown: SharedTheme.motion > 0 ? 0 : 1
    readonly property bool soft: blurred && GraphicsInfo.api !== GraphicsInfo.Software
                                 && !(typeof backend !== "undefined" && backend && backend.animationQuality === 0)

    opacity: shown
    scale: 0.965 + 0.035 * shown
    transform: Translate { y: (1 - reveal.shown) * 14 }
    layer.enabled: soft && (coming.running || going.running)
    layer.effect: MultiEffect { blurEnabled: true; blurMax: 24; blur: 1 - reveal.shown }

    SequentialAnimation {
        id: coming
        PauseAnimation { duration: Math.max(0, Math.min(reveal.order, 9)) * 80 }
        NumberAnimation { target: reveal; property: "shown"; to: 1; duration: 380; easing.type: Easing.OutCubic }
    }
    NumberAnimation { id: going; target: reveal; property: "shown"; to: 0; duration: 230; easing.type: Easing.InCubic }

    Component.onCompleted: if (SharedTheme.motion > 0 && !leaving) coming.start()
    onLeavingChanged: {
        if (SharedTheme.motion <= 0) return
        coming.stop(); going.stop()
        if (leaving) going.start()
        else coming.start()
    }
}

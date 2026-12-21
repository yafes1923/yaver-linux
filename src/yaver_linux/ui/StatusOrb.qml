// Yaver masaüstü durum küresi penceresi: şeffaf, çerçevesiz, üstte; yalnız küre ve kısa durum yazısı.
// Sohbet, döküm, düğme veya panel yoktur. Tıklama yalnız Yaver'i (veya bekleyen onayın ekranını) açar.
import QtQuick
import QtQuick.Window

Window {
    id: win
    required property var orb

    title: orb.windowTitle
    color: "transparent"
    flags: Qt.Window | Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
           | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint
    width: orb.windowWidth
    height: orb.windowHeight
    minimumWidth: orb.windowWidth; maximumWidth: orb.windowWidth
    minimumHeight: orb.windowHeight; maximumHeight: orb.windowHeight

    StatusOrbVisual {
        id: visual
        anchors.fill: parent
        orb: win.orb
        opacity: win.orb.softHidden ? 0 : 1
        Behavior on opacity { NumberAnimation { duration: 220 } }
    }

    MouseArea {
        anchors.fill: parent
        acceptedButtons: Qt.LeftButton
        cursorShape: Qt.PointingHandCursor
        enabled: !win.orb.softHidden
        property point pressAt
        property bool moved: false
        onPressed: function(mouse) { pressAt = Qt.point(mouse.x, mouse.y); moved = false }
        onPositionChanged: function(mouse) {
            if (!moved && pressed && Math.abs(mouse.x - pressAt.x) + Math.abs(mouse.y - pressAt.y) > 5) {
                moved = true
                win.orb.dragStarted()
                win.startSystemMove()
            }
        }
        onReleased: { if (!moved) win.orb.activate() }
    }
}

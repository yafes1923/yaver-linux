import QtQuick
import YaverUi 1.0

HolographicFace {
    id: face
    objectName: "yaverHolographicFaceItem"
    anchors.fill: parent
    Behavior on c1 { ColorAnimation { duration: 320 } }
    Behavior on c2 { ColorAnimation { duration: 320 } }
}

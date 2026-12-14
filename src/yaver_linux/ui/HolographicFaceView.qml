import QtQuick
import YaverUi 1.0

// Holografik Yüz: sahibin yerel referans görseli varsa GPU gölgelendiricisiyle onu canlandırır;
// yoksa prosedürel parçacık yüzüne döner. Özellik adları YaverPage bağlamalarıyla aynıdır.
Item {
    id: face
    objectName: "yaverHolographicFaceItem"
    anchors.fill: parent

    property real time: 0.0
    property real energy: 0.0
    property real speaking: 0.0
    property real busy: 0.0
    property real listening: 0.0
    property real muted: 0.0
    property color c1: "#2563eb"
    property color c2: "#38bdf8"
    Behavior on c1 { ColorAnimation { duration: 320 } }
    Behavior on c2 { ColorAnimation { duration: 320 } }

    readonly property string referenceSource: (typeof yaverFaceReference === "string") ? yaverFaceReference : ""
    readonly property string defaultSource: (typeof yaverFaceDefaultSource === "string") ? yaverFaceDefaultSource : ""
    readonly property string activeSource: referenceSource !== "" ? referenceSource : defaultSource
    readonly property bool referenceReady: activeSource !== "" && refImage.status === Image.Ready
                                           && faceShader.status !== ShaderEffect.Error

    Image {
        id: refImage
        source: face.activeSource
        visible: false
        asynchronous: true
        smooth: true
        mipmap: true
    }

    ShaderEffect {
        id: faceShader
        objectName: "yaverHolographicFaceShader"
        anchors.fill: parent
        visible: face.referenceReady
        property real time: face.time
        property real energy: face.energy
        property real speaking: face.speaking
        property real busy: face.busy
        property real listening: face.listening
        property real muted: face.muted
        property size res: Qt.size(width, height)
        property color c1: face.c1
        property color c2: face.c2
        property vector4d faceAnchors: (typeof yaverFaceAnchors !== "undefined" && yaverFaceAnchors && yaverFaceAnchors.length === 4)
                                   ? Qt.vector4d(yaverFaceAnchors[0], yaverFaceAnchors[1], yaverFaceAnchors[2], yaverFaceAnchors[3])
                                   : Qt.vector4d(0.376, 0.612, 0.411, 0.651)
        property variant src: refImage
        fragmentShader: "shaders/yaver_face.frag.qsb"
    }

    Loader {
        anchors.fill: parent
        active: !face.referenceReady && (face.activeSource === "" || refImage.status === Image.Error || faceShader.status === ShaderEffect.Error)
        sourceComponent: HolographicFace {
            time: face.time; energy: face.energy; speaking: face.speaking; busy: face.busy
            listening: face.listening; muted: face.muted; c1: face.c1; c2: face.c2
        }
    }
}

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: card
    Theme { id: theme }
    objectName: "imageCard"
    required property var imageData
    property string requestId: imageData.request_id || ""
    property string preview: ""
    property string loadError: ""
    visible: loadError.length === 0
    Layout.fillWidth: true
    implicitHeight: column.implicitHeight + 22
    radius: 12; color: theme.surfaceAlt; border.color: theme.border
    function updatePreview(result) { if (result.data) preview = result.data; if (result.error) loadError = result.error }
    onImageDataChanged: { preview = ""; loadError = ""; if (imageData) updatePreview(backend.images.resolve(imageData.image_url, requestId)) }
    Component.onCompleted: updatePreview(backend.images.resolve(imageData.image_url, requestId))
    Connections {
        target: backend.images
        function onReady(url, result) { if (url === card.imageData.image_url && result.request_id === card.requestId) card.updatePreview(result) }
    }

    UiDialog {
        id: lightbox
        objectName: "imageLightbox"
        parent: Overlay.overlay
        anchors.centerIn: parent
        modal: true
        width: Math.min(parent ? parent.width - 48 : 800, 820)
        height: Math.min(parent ? parent.height - 64 : 620, 620)
        title: card.imageData.title || "Görsel önizleme"
        footer: UiDialogActions {
            ActionButton { text: "Kaynağı aç ↗"; quiet: true; onClicked: backend.openSource(card.imageData.source_url) }
            ActionButton { text: "Kapat"; primary: true; onClicked: lightbox.close() }
        }
        ColumnLayout {
            anchors.fill: parent
            spacing: 8
            Image {
                Layout.fillWidth: true; Layout.fillHeight: true
                source: card.preview
                fillMode: Image.PreserveAspectFit
                asynchronous: true
                cache: false
            }
            Text {
                Layout.fillWidth: true
                text: (card.imageData.rights || "Kaynak atıflı görsel") + (card.imageData.domain ? " · " + card.imageData.domain : "")
                textFormat: Text.PlainText
                color: theme.muted
                font.pixelSize: 11
                wrapMode: Text.WordWrap
            }
        }
    }

    ColumnLayout {
        id: column
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
        anchors.margins: 11; spacing: 8
        Item {
            visible: loadError.length === 0
            Layout.fillWidth: true; implicitHeight: 196
            Rectangle {
                anchors.fill: parent
                radius: 8
                color: theme.inputBg
                border.color: theme.borderSubtle
            }
            Image {
                id: picture
                anchors.fill: parent; anchors.margins: 4
                source: card.preview
                asynchronous: true
                fillMode: Image.PreserveAspectFit
                cache: false
                sourceSize.width: 720; sourceSize.height: 480
            }
            MouseArea {
                anchors.fill: parent
                enabled: card.preview.length > 0 && picture.status === Image.Ready
                cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                onClicked: lightbox.open()
            }
            Text {
                objectName: "imagePlaceholder"
                anchors.centerIn: parent; width: parent.width - 20
                visible: card.preview.length === 0 || picture.status === Image.Error
                text: card.loadError || (picture.status === Image.Error ? "Görsel gösterilemiyor." : "Görsel yükleniyor…")
                color: theme.muted; wrapMode: Text.WordWrap; horizontalAlignment: Text.AlignHCenter
            }
        }
        Text {
            Layout.fillWidth: true
            text: card.imageData.title || "Görsel arama sonucu"
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: theme.text
            font.pixelSize: 13
            font.weight: Font.Medium
        }
        Text {
            Layout.fillWidth: true
            text: (card.imageData.rights || "Kullanım hakkı doğrulanmadı.")
                + (card.imageData.domain ? " · " + card.imageData.domain : "")
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: theme.muted
            font.pixelSize: 11
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            ActionButton {
                objectName: "imageSourceLink"
                text: "Görselin kaynak sayfasını aç ↗"
                quiet: true
                implicitHeight: 28
                onClicked: backend.openSource(card.imageData.source_url)
            }
            ActionButton {
                visible: card.preview.length > 0 && picture.status === Image.Ready
                text: "Büyüt"
                quiet: true
                implicitHeight: 28
                onClicked: lightbox.open()
            }
        }
    }
}

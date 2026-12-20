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
    property string fileInfo: ""   // biçim · çözünürlük · boyut; yalnız dosyadan ölçülür
    property bool fullTitle: false
    property string resolvedKey: ""
    property bool _completed: false
    readonly property bool localFile: String(imageData.source_url || "").indexOf("file://") === 0
    readonly property real aspect: picture.status === Image.Ready && picture.implicitHeight > 0 ? picture.implicitWidth / picture.implicitHeight : 0
    readonly property int maxPictureHeight: 360
    readonly property int pictureBoxHeight: loadError.length > 0
        ? 96
        : (aspect > 0 ? Math.max(150, Math.min(maxPictureHeight, Math.round(480 / aspect))) : 180)
    // Provider, model, version, duration and usage type of a generated image (only what the provider reported)
    readonly property string generationText: (imageData.generation_info || []).join("\n")
    visible: true
    Layout.fillWidth: true
    Layout.alignment: Qt.AlignTop
    Layout.maximumWidth: 560
    implicitHeight: column.implicitHeight + 22
    radius: 12; color: theme.surfaceAlt; border.color: theme.border
    function updatePreview(result) {
        if (!result) return
        if (result.data) {
            preview = result.data
            loadError = ""
        }
        if (result.file_info) fileInfo = result.file_info
        if (result.error) {
            preview = ""
            loadError = result.error
        }
    }
    function requestImage(force) {
        if (!imageData || !imageData.image_url) return
        const key = String(imageData.image_url) + "|" + String(requestId)
        if (!force && key === resolvedKey) return
        resolvedKey = key
        preview = ""
        loadError = ""
        fileInfo = ""
        updatePreview(backend.images.resolve(imageData.image_url, requestId))
    }
    function retryImage() {
        if (!imageData || !imageData.image_url) return
        resolvedKey = String(imageData.image_url) + "|" + String(requestId)
        preview = ""
        loadError = ""
        fileInfo = ""
        if (backend.images.retry) updatePreview(backend.images.retry(imageData.image_url, requestId))
        else updatePreview(backend.images.resolve(imageData.image_url, requestId))
    }
    onImageDataChanged: { if (_completed) requestImage(false) }
    Component.onCompleted: { _completed = true; requestImage(false) }
    Connections {
        target: backend ? backend.images : null
        function onReady(url, result) { if (imageData && url === card.imageData.image_url && result.request_id === card.requestId) card.updatePreview(result) }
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
            objectName: "imagePreviewBox"
            Layout.fillWidth: true
            implicitHeight: card.pictureBoxHeight
            Rectangle {
                anchors.fill: parent
                radius: 8
                color: theme.inputBg
                border.color: theme.borderSubtle
            }
            Image {
                id: picture
                anchors.fill: parent
                visible: card.loadError.length === 0 && card.preview.length > 0
                source: card.preview
                asynchronous: true
                fillMode: Image.PreserveAspectFit
                cache: false
                sourceSize.width: 960; sourceSize.height: 640; mipmap: true
            }
            MouseArea {
                anchors.fill: parent
                enabled: card.loadError.length === 0 && card.preview.length > 0 && picture.status === Image.Ready
                cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                onClicked: lightbox.open()
            }
            ColumnLayout {
                anchors.centerIn: parent
                width: Math.max(0, parent.width - 24)
                spacing: 4
                visible: card.loadError.length > 0 || card.preview.length === 0 || picture.status === Image.Error
                Text {
                    objectName: "imagePlaceholder"
                    Layout.fillWidth: true
                    text: card.loadError.length > 0 || picture.status === Image.Error ? "Önizleme yüklenemedi" : "Görsel yükleniyor…"
                    textFormat: Text.PlainText
                    color: theme.textSecondary
                    font.pixelSize: 12
                    font.weight: Font.Medium
                    wrapMode: Text.WordWrap
                    horizontalAlignment: Text.AlignHCenter
                }
                Text {
                    objectName: "imageErrorDetail"
                    Layout.fillWidth: true
                    visible: card.loadError.length > 0 && card.loadError !== "Önizleme yüklenemedi"
                    text: card.loadError
                    textFormat: Text.PlainText
                    color: theme.muted
                    font.pixelSize: 11
                    wrapMode: Text.WordWrap
                    horizontalAlignment: Text.AlignHCenter
                }
            }
        }
        Text {
            id: titleText
            objectName: "imageTitle"
            Layout.fillWidth: true
            text: card.imageData.title || "Görsel arama sonucu"
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            maximumLineCount: card.fullTitle ? 40 : 2
            elide: Text.ElideRight
            color: theme.text
            font.pixelSize: 13
            font.weight: Font.Medium
        }
        Text {
            Layout.fillWidth: true
            objectName: "imageFacts"
            text: [card.imageData.rights || "Kullanım hakkı doğrulanmadı.", card.fileInfo || card.imageData.domain || ""].filter(Boolean).join(" · ")
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: theme.muted
            font.pixelSize: 11
        }
        Text {
            objectName: "imageGenerationInfo"
            Layout.fillWidth: true
            visible: text.length > 0
            text: card.generationText
            textFormat: Text.PlainText
            wrapMode: Text.WordWrap
            color: theme.muted
            font.pixelSize: 11
            Accessible.role: Accessible.StaticText
            Accessible.name: text
        }
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            ActionButton {
                objectName: "imageSourceLink"
                text: card.localFile ? "Dosyayı aç" : "Görselin kaynak sayfasını aç ↗"
                quiet: true
                implicitHeight: 28
                onClicked: backend.openSource(card.imageData.source_url)
            }
            ActionButton {
                objectName: "imageRetryButton"
                visible: card.loadError.length > 0 || picture.status === Image.Error
                text: "Tekrar dene"
                quiet: true
                implicitHeight: 28
                onClicked: card.retryImage()
            }
            ActionButton {
                objectName: "imageTitleToggle"
                visible: titleText.truncated || card.fullTitle
                text: card.fullTitle ? "Açıklamayı daralt" : "Açıklamanın tamamı"
                quiet: true
                implicitHeight: 28
                onClicked: card.fullTitle = !card.fullTitle
            }
            ActionButton {
                visible: card.loadError.length === 0 && card.preview.length > 0 && picture.status === Image.Ready
                text: "Büyüt"
                quiet: true
                implicitHeight: 28
                onClicked: lightbox.open()
            }
        }
    }
}

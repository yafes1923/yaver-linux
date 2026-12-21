import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

Rectangle {
    id: card
    Theme { id: theme }
    objectName: "imageCard"
    required property var imageData
    // Optional gallery list for multi-image lightbox navigation (backward-compatible)
    property var galleryImages: []
    property int galleryIndex: 0
    property int _activeGalleryIdx: galleryIndex

    readonly property bool hasGallery: (galleryImages || []).length > 1
    readonly property var lightboxItem: hasGallery
        ? (galleryImages[Math.max(0, Math.min(_activeGalleryIdx, galleryImages.length - 1))] || imageData)
        : imageData

    property string requestId: (imageData && imageData.request_id) ? String(imageData.request_id) : ""
    property string preview: ""
    property string lightboxPreview: ""
    property string loadError: ""
    property string fileInfo: ""   // biçim · çözünürlük · boyut; yalnız dosyadan ölçülür
    property bool fullTitle: false
    property string resolvedKey: ""
    property bool _completed: false
    readonly property bool localFile: String((imageData && imageData.source_url) || "").indexOf("file://") === 0
    readonly property real aspect: picture.status === Image.Ready && picture.implicitHeight > 0 ? picture.implicitWidth / picture.implicitHeight : 0
    readonly property bool isErrorState: loadError.length > 0 || picture.status === Image.Error
    readonly property real boxWidth: Math.max(180, (card.width > 0 ? card.width - 22 : 480))
    readonly property int maxPictureHeight: 360
    readonly property int pictureBoxHeight: isErrorState
        ? 72
        : (aspect > 0 ? Math.max(120, Math.min(maxPictureHeight, Math.round(boxWidth / aspect))) : 140)
    // Provider, model, version, duration and usage type of a generated image (only what the provider reported)
    readonly property string generationText: ((imageData && imageData.generation_info) || []).join("\n")
    readonly property string titleDisplay: (imageData && imageData.title) ? String(imageData.title).trim() : ""
    readonly property string factsDisplay: [((imageData && imageData.rights) || ""), fileInfo || (imageData && imageData.domain) || ""].filter(Boolean).join(" · ")
    visible: true
    Layout.fillWidth: true
    Layout.alignment: Qt.AlignTop
    Layout.maximumWidth: 560
    implicitHeight: column.implicitHeight + 20
    radius: 12; color: theme.surfaceAlt; border.width: 1; border.color: theme.border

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
        if (typeof backend !== "undefined" && backend && backend.images) {
            updatePreview(backend.images.resolve(imageData.image_url, requestId))
        } else if (String(imageData.image_url).indexOf("file://") === 0 || String(imageData.image_url).indexOf("data:image/") === 0) {
            preview = String(imageData.image_url)
        }
    }
    function retryImage() {
        if (!imageData || !imageData.image_url) return
        resolvedKey = String(imageData.image_url) + "|" + String(requestId)
        preview = ""
        loadError = ""
        fileInfo = ""
        if (typeof backend !== "undefined" && backend && backend.images) {
            if (backend.images.retry) updatePreview(backend.images.retry(imageData.image_url, requestId))
            else updatePreview(backend.images.resolve(imageData.image_url, requestId))
        }
    }
    function openLightboxAt(idx) {
        _activeGalleryIdx = hasGallery ? Math.max(0, Math.min(idx, galleryImages.length - 1)) : 0
        syncLightboxPreview()
        lightbox.open()
    }
    function syncLightboxPreview() {
        var item = card.lightboxItem
        if (!item) { lightboxPreview = ""; return }
        if (!hasGallery || item.image_url === (imageData && imageData.image_url)) {
            lightboxPreview = card.preview
            return
        }
        lightboxPreview = ""
        if (typeof backend !== "undefined" && backend && backend.images && item.image_url) {
            var res = backend.images.resolve(item.image_url, item.request_id || "")
            if (res && res.data) lightboxPreview = res.data
        } else if (item.image_url && String(item.image_url).indexOf("file://") === 0) {
            lightboxPreview = String(item.image_url)
        }
    }

    onImageDataChanged: { if (_completed) requestImage(false) }
    Component.onCompleted: { _completed = true; requestImage(false) }
    Connections {
        target: (typeof backend !== "undefined" && backend) ? backend.images : null
        function onReady(url, result) {
            if (imageData && url === card.imageData.image_url && result.request_id === card.requestId) {
                card.updatePreview(result)
            }
            if (lightbox.visible && card.lightboxItem && url === card.lightboxItem.image_url && result && result.data) {
                card.lightboxPreview = result.data
            }
        }
    }

    UiDialog {
        id: lightbox
        objectName: "imageLightbox"
        parent: Overlay.overlay
        anchors.centerIn: parent
        modal: true
        width: Math.min(parent ? parent.width - 48 : 840, 860)
        height: Math.min(parent ? parent.height - 64 : 640, 640)
        title: ((card.lightboxItem && card.lightboxItem.title) || "Görsel önizleme")
            + (card.hasGallery ? (" (" + (card._activeGalleryIdx + 1) + " / " + card.galleryImages.length + ")") : "")
        footer: UiDialogActions {
            ActionButton {
                visible: card.hasGallery
                text: "◀ Önceki"
                quiet: true
                enabled: card._activeGalleryIdx > 0
                onClicked: { card._activeGalleryIdx -= 1; card.syncLightboxPreview() }
            }
            ActionButton {
                visible: card.hasGallery
                text: "Sonraki ▶"
                quiet: true
                enabled: card._activeGalleryIdx < card.galleryImages.length - 1
                onClicked: { card._activeGalleryIdx += 1; card.syncLightboxPreview() }
            }
            ActionButton {
                text: "Kaynağı aç ↗"
                quiet: true
                visible: !!(card.lightboxItem && card.lightboxItem.source_url)
                onClicked: if (typeof backend !== "undefined" && backend) backend.openSource(card.lightboxItem.source_url)
            }
            ActionButton { text: "Kapat"; primary: true; onClicked: lightbox.close() }
        }
        ColumnLayout {
            anchors.fill: parent
            spacing: 8
            Image {
                Layout.fillWidth: true; Layout.fillHeight: true
                source: lightbox.visible ? (card.lightboxPreview || card.preview) : ""
                fillMode: Image.PreserveAspectFit
                asynchronous: true
                cache: false
            }
            Text {
                Layout.fillWidth: true
                text: ((card.lightboxItem && card.lightboxItem.rights) || "Kaynak atıflı görsel")
                    + ((card.lightboxItem && card.lightboxItem.domain) ? " · " + card.lightboxItem.domain : "")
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
        anchors.margins: 10; spacing: 6
        Item {
            objectName: "imagePreviewBox"
            Layout.fillWidth: true
            implicitHeight: card.pictureBoxHeight
            Layout.preferredHeight: card.pictureBoxHeight
            Rectangle {
                anchors.fill: parent
                radius: 8
                color: theme.inputBg
                border.width: 1
                border.color: theme.borderSubtle
            }
            Image {
                id: picture
                anchors.fill: parent
                visible: !card.isErrorState && card.preview.length > 0 && status === Image.Ready
                source: card.preview
                asynchronous: true
                fillMode: Image.PreserveAspectFit
                cache: false
                sourceSize.width: 960; sourceSize.height: 640; mipmap: true
            }
            MouseArea {
                anchors.fill: parent
                enabled: !card.isErrorState && card.preview.length > 0 && picture.status === Image.Ready
                cursorShape: enabled ? Qt.PointingHandCursor : Qt.ArrowCursor
                onClicked: card.openLightboxAt(card.galleryIndex)
            }
            RowLayout {
                anchors.centerIn: parent
                width: Math.max(0, parent.width - 24)
                spacing: 8
                visible: card.isErrorState || card.preview.length === 0 || picture.status !== Image.Ready
                Item { Layout.fillWidth: true }
                LineIcon {
                    visible: card.isErrorState
                    kind: "alert"
                    Layout.preferredWidth: 16; Layout.preferredHeight: 16
                    ink: theme.muted
                }
                ColumnLayout {
                    spacing: 2
                    Text {
                        objectName: "imagePlaceholder"
                        text: card.isErrorState ? "Önizleme yüklenemedi" : "Görsel yükleniyor…"
                        textFormat: Text.PlainText
                        color: theme.textSecondary
                        font.pixelSize: 12
                        font.weight: Font.Medium
                        wrapMode: Text.WordWrap
                        horizontalAlignment: Text.AlignHCenter
                    }
                    Text {
                        objectName: "imageErrorDetail"
                        visible: card.loadError.length > 0 && card.loadError !== "Önizleme yüklenemedi"
                        text: card.loadError
                        textFormat: Text.PlainText
                        color: theme.muted
                        font.pixelSize: 11
                        wrapMode: Text.WordWrap
                        horizontalAlignment: Text.AlignHCenter
                    }
                }
                Item { Layout.fillWidth: true }
            }
        }
        Text {
            id: titleText
            objectName: "imageTitle"
            visible: text.length > 0
            Layout.fillWidth: true
            text: card.titleDisplay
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
            visible: text.length > 0
            text: card.factsDisplay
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
        Flow {
            Layout.fillWidth: true
            spacing: 6
            visible: Boolean((card.imageData && card.imageData.source_url) || card.isErrorState || titleText.truncated || card.fullTitle || (!card.isErrorState && card.preview.length > 0 && picture.status === Image.Ready))
            ActionButton {
                objectName: "imageSourceLink"
                visible: Boolean(card.imageData && card.imageData.source_url)
                text: card.localFile ? "Dosyayı aç" : "Kaynağı aç ↗"
                quiet: true
                compact: true
                implicitHeight: 28
                onClicked: if (typeof backend !== "undefined" && backend) backend.openSource(card.imageData.source_url)
            }
            ActionButton {
                objectName: "imageRetryButton"
                visible: card.isErrorState
                text: "Tekrar dene"
                quiet: true
                compact: true
                implicitHeight: 28
                onClicked: card.retryImage()
            }
            ActionButton {
                objectName: "imageTitleToggle"
                visible: titleText.truncated || card.fullTitle
                text: card.fullTitle ? "Daralt" : "Tamamı"
                quiet: true
                compact: true
                implicitHeight: 28
                onClicked: card.fullTitle = !card.fullTitle
            }
            ActionButton {
                visible: !card.isErrorState && card.preview.length > 0 && picture.status === Image.Ready
                text: card.hasGallery ? "Galeri" : "Büyüt"
                quiet: true
                compact: true
                implicitHeight: 28
                onClicked: card.openLightboxAt(card.galleryIndex)
            }
        }
    }
}

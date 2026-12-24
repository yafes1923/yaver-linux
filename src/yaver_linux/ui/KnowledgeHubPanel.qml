import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SurfaceCard {
    id: hubRoot

    // Can be embedded directly into MemorySettings.qml or SettingsPage.qml (like MemorySettings.qml).
    property bool embedded: false
    // Optional explicit controller override for standalone tests or decoupled pages;
    // falls back to `backend.knowledgeHub` when running inside Yaver Linux.
    property var hubController: null
    readonly property var hub: hubController !== null
        ? hubController
        : (typeof backend !== "undefined" && backend !== null && typeof backend.knowledgeHub !== "undefined"
            ? backend.knowledgeHub
            : null)

    // Signals allow parent containers (Main.qml / SettingsPage.qml) to intercept or forward actions.
    signal addFolderRequested(string folderPath)
    signal removeFolderRequested(string folderPath)
    signal syncAllRequested()
    signal clearIndexRequested()
    signal searchRequested(string query, string kind, string dateFrom, string dateTo, string taskStatus)
    signal resultActivated(var result)

    Theme { id: theme }

    readonly property bool hubBusy: hub !== null && Boolean(hub.busy)
    readonly property var statsData: (hub !== null && hub.stats) ? hub.stats : ({
        rootCount: 0,
        documentCount: 0,
        linkCount: 0,
        excludedCount: 0,
        indexSizeBytes: 0,
        indexSizeMb: 0,
        lastScannedAt: "",
        roots: []
    })
    readonly property var indexedRoots: (hub !== null && hub.roots) ? hub.roots : (statsData.roots || [])
    readonly property var searchResults: (hub !== null && hub.searchResults) ? hub.searchResults : []
    readonly property string hubStatusText: (hub !== null && hub.status) ? String(hub.status) : ""

    readonly property var kindCodes: ["all", "conversation", "document", "task"]
    readonly property var kindLabels: ["Tümü", "Sohbetler", "Belgeler", "Görevler"]
    readonly property var statusCodes: ["", "completed", "partial", "interrupted", "failed", "pending"]
    readonly property var statusLabels: ["Tüm durumlar", "Tamamlandı", "Kısmen tamamlandı", "Yarım kaldı / İptal", "Başarısız", "Beklemede"]

    color: embedded ? "transparent" : theme.surface
    border.color: embedded ? "transparent" : theme.border
    border.width: embedded ? 0 : 1
    implicitHeight: body.implicitHeight + (embedded ? 0 : 36)

    function formatSize(bytesVal) {
        var b = Number(bytesVal || 0)
        if (b < 1024) return b + " B"
        if (b < 1024 * 1024) return (b / 1024).toFixed(1) + " KB"
        return (b / (1024 * 1024)).toFixed(2) + " MB"
    }

    function formatTurkishDate(rawVal) {
        var s = String(rawVal || "").trim()
        if (!s) return ""
        // Stored times carry their zone (UTC); show them on the reader's clock
        if (/T.*(Z|[+-]\d{2}:?\d{2})$/.test(s)) {
            var zoned = new Date(s.replace(/(\.\d{3})\d+/, "$1"))
            if (!isNaN(zoned.getTime())) return Qt.formatDateTime(zoned, "dd.MM.yyyy HH:mm")
        }
        var m = /^(\d{4})-(\d{2})-(\d{2})(?:[T ](\d{2}:\d{2}))?/.exec(s)
        if (m) {
            return m[3] + "." + m[2] + "." + m[1] + (m[4] ? (" " + m[4]) : "")
        }
        var d = new Date(s)
        if (!isNaN(d.getTime())) {
            return Qt.formatDateTime(d, "dd.MM.yyyy HH:mm")
        }
        return s
    }

    function runAddFolder() {
        var trimmed = folderInput.text.trim()
        if (!trimmed.length) return
        addFolderRequested(trimmed)
        if (hub !== null && typeof hub.addFolder === "function") {
            hub.addFolder(trimmed)  // the text stays until the folder is really added
        }
    }

    Connections {
        target: hubRoot.hub
        ignoreUnknownSignals: true
        function onFolderAdded(path) { if (folderInput.text.trim() === path) folderInput.text = "" }
    }

    FolderPicker {
        id: folderDialog
        objectName: "knowledgeHubFolderDialog"
        title: "Bilgi Merkezi için klasör seçin"
        acceptLabel: "Bu klasörü ekle"
        homeAllowed: false
        homeNote: "Ev klasörünün tamamı eklenemez; içinden bir klasör açın."
        onAccepted: if (hubRoot.hub !== null && typeof hubRoot.hub.addFolderUrl === "function") hubRoot.hub.addFolderUrl(selectedFolder.toString())
    }

    function runRemoveFolder(path) {
        removeFolderRequested(path)
        if (hub !== null && typeof hub.removeFolder === "function") {
            hub.removeFolder(path)
        }
    }

    function runSyncAll() {
        syncAllRequested()
        if (hub !== null && typeof hub.syncAll === "function") {
            hub.syncAll()
        }
    }

    function runClearIndex() {
        clearIndexRequested()
        if (hub !== null && typeof hub.clearIndex === "function") {
            hub.clearIndex()
        }
    }

    function runUnifiedSearch() {
        if (hubBusy) return
        var q = searchField.text.trim()
        var kind = kindCodes[Math.max(0, kindFilter.currentIndex)] || "all"
        var st = statusFilter.enabled ? (statusCodes[Math.max(0, statusFilter.currentIndex)] || "") : ""
        var df = dateFromField.text.trim()
        var dt = dateToField.text.trim()
        searchRequested(q, kind, df, dt, st)
        if (hub !== null && typeof hub.search === "function") {
            hub.search(q, kind, df, dt, st)
        }
    }

    function openResult(item) {
        if (!item) return
        resultActivated(item)
        if (hub !== null && typeof hub.openSearchResult === "function") {
            hub.openSearchResult(item)
        } else if (typeof backend !== "undefined" && backend !== null && item.target) {
            if (item.target.type === "conversation" && item.target.conversation_id && typeof backend.openConversation === "function") {
                backend.openConversation(String(item.target.conversation_id))
            }
        }
    }

    UiDialog {
        id: confirmClearDialog
        objectName: "knowledgeHubClearDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        title: "Kişisel Bilgi Merkezi indeksi temizlensin mi?"
        glyph: "trash"
        tone: "error"
        footer: UiDialogActions {
            ActionButton { text: "Vazgeç"; onClicked: confirmClearDialog.reject() }
            ActionButton {
                objectName: "confirmClearKnowledgeHub"
                text: "Tüm indeksi temizle"
                tone: "danger"
                primary: true
                consent: true
                enabled: !hubRoot.hubBusy
                onClicked: confirmClearDialog.accept()
            }
        }
        onAccepted: hubRoot.runClearIndex()
        Text {
            width: parent.width
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            color: theme.textSecondary
            font.pixelSize: theme.fontBody
            text: "İndekslenmiş tüm klasör bağlantıları, yerel arama kayıtları ve belge ilişkileri silinecek. Disk üzerindeki gerçek belgeleriniz etkilenmez."
        }
    }

    UiDialog {
        id: confirmRemoveFolderDialog
        objectName: "knowledgeHubRemoveFolderDialog"
        property string targetPath: ""
        parent: Overlay.overlay
        anchors.centerIn: parent
        title: "Seçilen klasör indeksten kaldırılsın mı?"
        glyph: "alert"
        tone: "warning"
        footer: UiDialogActions {
            ActionButton { text: "Vazgeç"; onClicked: confirmRemoveFolderDialog.reject() }
            ActionButton {
                objectName: "confirmRemoveKnowledgeFolder"
                text: "Klasörü kaldır"
                tone: "danger"
                primary: true
                consent: true
                enabled: !hubRoot.hubBusy
                onClicked: confirmRemoveFolderDialog.accept()
            }
        }
        onAccepted: hubRoot.runRemoveFolder(targetPath)
        Text {
            width: parent.width
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            color: theme.textSecondary
            font.pixelSize: theme.fontBody
            text: "Klasör artık aranmayacak ve indeks kayıtları temizlenecek. Disk üzerindeki dosyalarınız silinmez.\n\n" + confirmRemoveFolderDialog.targetPath
        }
    }

    UiDialog {
        id: confirmRemoveDocumentDialog
        objectName: "knowledgeHubRemoveDocumentDialog"
        property int documentId: 0
        parent: Overlay.overlay
        anchors.centerIn: parent
        title: "Belge indeksten kaldırılsın mı?"
        glyph: "trash"
        tone: "warning"
        footer: UiDialogActions {
            ActionButton { text: "Vazgeç"; onClicked: confirmRemoveDocumentDialog.reject() }
            ActionButton {
                objectName: "confirmRemoveKnowledgeDocument"
                text: "İndeksten kaldır"
                tone: "danger"
                primary: true
                consent: true
                enabled: !hubRoot.hubBusy && confirmRemoveDocumentDialog.documentId > 0
                onClicked: confirmRemoveDocumentDialog.accept()
            }
        }
        onAccepted: {
            if (hubRoot.hub !== null && typeof hubRoot.hub.removeDocument === "function")
                hubRoot.hub.removeDocument(documentId)
        }
        Text {
            width: parent.width
            text: "Belge sonraki taramalara dahil edilmeyecek. Diskteki dosya korunur."
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            color: theme.textSecondary
            font.pixelSize: theme.fontBody
        }
    }

    ColumnLayout {
        id: body
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: hubRoot.embedded ? 0 : 18
        spacing: 12

        // ---- Header ----
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            visible: !hubRoot.embedded
            LineIcon { kind: "layers"; width: 20; height: 20; ink: theme.accent }
            Text {
                Layout.fillWidth: true
                text: "Kişisel Bilgi Merkezi"
                textFormat: Text.PlainText
                color: theme.text
                font.pixelSize: theme.fontTitle
                font.weight: Font.DemiBold
            }
        }

        Text {
            Layout.fillWidth: true
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            color: theme.muted
            font.pixelSize: theme.fontSmall
            text: "Arama bilgisayarınızda çalışır. Belge aramasına yalnızca eklediğiniz klasörler dahil edilir."
        }

        // ---- Coverage Summary Tiles ----
        GridLayout {
            Layout.fillWidth: true
            columns: width > 560 ? 4 : 2
            columnSpacing: 10
            rowSpacing: 10

            Repeater {
                model: [
                    { label: "Klasör", value: String(hubRoot.statsData.rootCount || 0), glyph: "layers" },
                    { label: "İndeksli Belge", value: String(hubRoot.statsData.documentCount || 0), glyph: "file" },
                    { label: "İndeks Boyutu", value: hubRoot.formatSize(hubRoot.statsData.indexSizeBytes || 0), glyph: "disk" },
                    { label: "Korunan Gizli Dosya", value: String(hubRoot.statsData.excludedCount || 0), glyph: "shield" }
                ]
                delegate: Rectangle {
                    required property var modelData
                    Layout.fillWidth: true
                    implicitHeight: 62
                    radius: theme.radiusControl
                    color: theme.surfaceAlt
                    border.width: 1
                    border.color: theme.borderSubtle
                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 10
                        spacing: 3
                        RowLayout {
                            spacing: 6
                            LineIcon { kind: modelData.glyph; width: 14; height: 14; ink: theme.accent }
                            Text {
                                Layout.fillWidth: true
                                text: modelData.label
                                textFormat: Text.PlainText
                                elide: Text.ElideRight
                                color: theme.muted
                                font.pixelSize: 12
                            }
                        }
                        Text {
                            text: modelData.value
                            textFormat: Text.PlainText
                            color: theme.text
                            font.pixelSize: 18
                            font.weight: Font.DemiBold
                        }
                    }
                }
            }
        }

        // ---- Privacy & Exclusion Notice ----
        Notice {
            Layout.fillWidth: true
            tone: "info"
            text: "Gizlilik koruması etkin: Ev klasörünüz varsayılan olarak taranmaz. Parola depoları, özel anahtarlar, gizli ayar dosyaları (.env, .ssh, .gnupg) ve tarayıcı çerezleri her zaman hariç tutulur."
                + (hubRoot.statsData.lastScannedAt ? (" · Son tarama: " + hubRoot.formatTurkishDate(hubRoot.statsData.lastScannedAt)) : "")
        }

        Notice {
            Layout.fillWidth: true
            visible: Boolean(hubRoot.statsData.indexingPausedReason)
            tone: "warning"
            text: String(hubRoot.statsData.indexingPausedReason || "")
        }

        // ---- Indexed Folders Section ----
        Text {
            text: "İndekslenen Klasörler"
            textFormat: Text.PlainText
            color: theme.text
            font.pixelSize: 15
            font.weight: Font.DemiBold
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            ActionButton {
                objectName: "knowledgeHubBrowseFolderBtn"
                text: "Klasör seç…"
                glyph: "plus"
                primary: true
                enabled: !hubRoot.hubBusy
                onClicked: folderDialog.open()
            }
            SettingInput {
                id: folderInput
                objectName: "knowledgeHubFolderInput"
                Layout.fillWidth: true
                placeholderText: "ya da klasör yolunu yazın (ör. ~/Belgeler/Notlar)"
                enabled: !hubRoot.hubBusy
                onAccepted: hubRoot.runAddFolder()
            }
            ActionButton {
                objectName: "knowledgeHubAddFolderBtn"
                text: "Yolu ekle"
                quiet: true
                enabled: !hubRoot.hubBusy && folderInput.text.trim().length > 0
                onClicked: hubRoot.runAddFolder()
            }
        }

        Flow {
            Layout.fillWidth: true
            spacing: 8
            ActionButton {
                objectName: "knowledgeHubSyncBtn"
                text: "Şimdi Yenile"
                glyph: "refresh"
                compact: true
                enabled: !hubRoot.hubBusy && hubRoot.indexedRoots.length > 0
                onClicked: hubRoot.runSyncAll()
            }
            ActionButton {
                objectName: "knowledgeHubClearBtn"
                text: "Tümünü Temizle"
                glyph: "trash"
                tone: "danger"
                compact: true
                enabled: !hubRoot.hubBusy && (hubRoot.indexedRoots.length > 0 || Number(hubRoot.statsData.documentCount || 0) > 0)
                onClicked: confirmClearDialog.open()
            }
        }

        ListView {
            id: rootsList
            objectName: "knowledgeHubRootsList"
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(180, Math.max(48, contentHeight + 6))
            visible: count > 0
            clip: true
            spacing: 6
            model: hubRoot.indexedRoots
            ScrollBar.vertical: UiScrollBar {}
            delegate: Rectangle {
                required property var modelData
                width: ListView.view.width
                implicitHeight: rootRow.implicitHeight + 16
                radius: theme.radiusControl
                color: theme.surfaceAlt
                border.width: 1
                border.color: theme.borderSubtle
                RowLayout {
                    id: rootRow
                    anchors.fill: parent
                    anchors.margins: 8
                    spacing: 10
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 2
                        Text {
                            Layout.fillWidth: true
                            text: String(modelData.label || modelData.path || "")
                            textFormat: Text.PlainText
                            elide: Text.ElideRight
                            color: theme.text
                            font.pixelSize: theme.fontBody
                            font.weight: Font.Medium
                        }
                        Text {
                            Layout.fillWidth: true
                            text: String(modelData.path || "")
                            textFormat: Text.PlainText
                            elide: Text.ElideMiddle
                            color: theme.muted
                            font.pixelSize: 12
                        }
                        Text {
                            Layout.fillWidth: true
                            text: String(modelData.fileCount || 0) + " belge · "
                                + String(modelData.excludedCount || 0) + " gizli dosya hariç tutuldu"
                                + (modelData.lastScannedAt ? (" · Son tarama: " + hubRoot.formatTurkishDate(modelData.lastScannedAt)) : "")
                            textFormat: Text.PlainText
                            elide: Text.ElideRight
                            color: theme.subtle
                            font.pixelSize: 12
                        }
                    }
                    ActionButton {
                        text: "Kaldır"
                        glyph: "trash"
                        tone: "danger"
                        compact: true
                        enabled: !hubRoot.hubBusy
                        onClicked: {
                            confirmRemoveFolderDialog.targetPath = String(modelData.path || "")
                            confirmRemoveFolderDialog.open()
                        }
                    }
                }
            }
        }

        EmptyState {
            Layout.fillWidth: true
            objectName: "knowledgeHubEmptyRoots"
            visible: hubRoot.indexedRoots.length === 0
            glyph: "layers"
            text: "Henüz eklenmiş klasör yok. Aramaya belge eklemek için yukarıdaki «Klasör seç…» düğmesine basın."
        }

        // ---- Divider ----
        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 1
            color: theme.borderSubtle
        }

        // ---- Unified Local Search Section ----
        Text {
            text: "Gelişmiş Sohbet, Belge ve Görev Araması"
            textFormat: Text.PlainText
            color: theme.text
            font.pixelSize: 15
            font.weight: Font.DemiBold
        }

        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            UiSearchField {
                id: searchField
                objectName: "knowledgeHubSearchField"
                Layout.fillWidth: true
                placeholderText: "Sohbet, belge veya görevlerde ara…"
                enabled: !hubRoot.hubBusy
                onAccepted: hubRoot.runUnifiedSearch()
            }
            ActionButton {
                objectName: "knowledgeHubSearchBtn"
                text: "Ara"
                glyph: "search"
                primary: true
                enabled: !hubRoot.hubBusy
                onClicked: hubRoot.runUnifiedSearch()
            }
            ActionButton {
                objectName: "knowledgeHubResetSearchBtn"
                text: "Temizle"
                quiet: true
                enabled: !hubRoot.hubBusy
                onClicked: {
                    searchField.text = ""
                    dateFromField.text = ""
                    dateToField.text = ""
                    kindFilter.currentIndex = 0
                    statusFilter.currentIndex = 0
                    hubRoot.runUnifiedSearch()
                }
            }
        }

        // ---- Filter Bar (Kind, Task Status, Date Range) ----
        Flow {
            Layout.fillWidth: true
            spacing: 8

            UiCombo {
                id: kindFilter
                objectName: "knowledgeHubKindFilter"
                label: "Arama türü"
                model: hubRoot.kindLabels
                currentIndex: 0
                onActivated: hubRoot.runUnifiedSearch()
            }

            UiCombo {
                id: statusFilter
                objectName: "knowledgeHubStatusFilter"
                label: "Görev durumu"
                model: hubRoot.statusLabels
                currentIndex: 0
                enabled: kindFilter.currentIndex === 0 || kindFilter.currentIndex === 3
                onActivated: hubRoot.runUnifiedSearch()
            }

            SettingInput {
                id: dateFromField
                objectName: "knowledgeHubDateFrom"
                implicitWidth: 140
                placeholderText: "Başlangıç YYYY-AA-GG"
                onAccepted: hubRoot.runUnifiedSearch()
            }

            SettingInput {
                id: dateToField
                objectName: "knowledgeHubDateTo"
                implicitWidth: 140
                placeholderText: "Bitiş YYYY-AA-GG"
                onAccepted: hubRoot.runUnifiedSearch()
            }
        }

        // ---- Clickable Search Results ----
        ListView {
            id: resultsList
            objectName: "knowledgeHubResultsList"
            Layout.fillWidth: true
            Layout.preferredHeight: Math.min(280, Math.max(64, contentHeight + 8))
            visible: count > 0
            clip: true
            spacing: 8
            model: hubRoot.searchResults
            ScrollBar.vertical: UiScrollBar {}

            delegate: Rectangle {
                id: resultCard
                required property var modelData
                readonly property bool isDocument: modelData.kind === "document"
                readonly property int documentId: Number(modelData.doc_id || (modelData.target && modelData.target.doc_id) || 0)
                width: ListView.view.width
                implicitHeight: resultCol.implicitHeight + 18
                radius: theme.radiusControl
                color: resultMouse.containsMouse ? theme.buttonHover : theme.surfaceAlt
                border.width: 1
                border.color: resultMouse.containsMouse ? theme.accentBorder : theme.borderSubtle

                MouseArea {
                    id: resultMouse
                    anchors.fill: parent
                    hoverEnabled: true
                    cursorShape: Qt.PointingHandCursor
                    onClicked: hubRoot.openResult(resultCard.modelData)
                }

                ColumnLayout {
                    id: resultCol
                    anchors.fill: parent
                    anchors.margins: 10
                    spacing: 4

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8

                        Rectangle {
                            radius: 6
                            color: modelData.kind === "document" ? theme.selectedBg
                                : modelData.kind === "task" ? theme.raised : theme.buttonBg
                            border.width: 1
                            border.color: theme.border
                            implicitHeight: 22
                            implicitWidth: kindBadgeText.implicitWidth + 14
                            Text {
                                id: kindBadgeText
                                anchors.centerIn: parent
                                text: String(modelData.kindLabel || modelData.kind || "Kayıt")
                                textFormat: Text.PlainText
                                color: theme.accentSoft
                                font.pixelSize: 12
                                font.weight: Font.Medium
                            }
                        }

                        Text {
                            Layout.fillWidth: true
                            text: String(modelData.title || "")
                            textFormat: Text.PlainText
                            elide: Text.ElideRight
                            color: theme.text
                            font.pixelSize: theme.fontBody
                            font.weight: Font.DemiBold
                        }

                        Text {
                            visible: Boolean(modelData.statusLabel)
                            text: String(modelData.statusLabel || "")
                            textFormat: Text.PlainText
                            color: modelData.status === "completed" ? theme.success
                                : modelData.status === "failed" ? theme.danger
                                : modelData.status === "partial" || modelData.status === "interrupted" ? theme.warning
                                : theme.info
                            font.pixelSize: 12
                            font.weight: Font.Medium
                        }

                        Text {
                            visible: Boolean(modelData.timestamp)
                            text: hubRoot.formatTurkishDate(modelData.timestamp)
                            textFormat: Text.PlainText
                            color: theme.subtle
                            font.pixelSize: 12
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        visible: Boolean(modelData.snippet)
                        text: String(modelData.snippet || "")
                        textFormat: Text.PlainText
                        wrapMode: Text.WordWrap
                        maximumLineCount: 3
                        elide: Text.ElideRight
                        color: theme.textSecondary
                        font.pixelSize: theme.fontSmall
                    }

                    Text {
                        Layout.fillWidth: true
                        visible: resultCard.isDocument && Boolean(modelData.display_path)
                        text: "Kaynak: " + String(modelData.display_path || "")
                            + (modelData.location_label ? " · " + String(modelData.location_label) : "")
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        color: theme.textSecondary
                        font.pixelSize: theme.fontBody
                    }

                    Flow {
                        Layout.fillWidth: true
                        visible: resultCard.isDocument
                        spacing: 8
                        ActionButton {
                            objectName: "knowledgeHubOpenDocument"
                            text: "Dosyayı aç"
                            compact: true
                            enabled: !hubRoot.hubBusy
                            onClicked: hubRoot.openResult(resultCard.modelData)
                        }
                        ActionButton {
                            objectName: "knowledgeHubRemoveDocument"
                            text: "İndeksten kaldır"
                            compact: true
                            quiet: true
                            visible: resultCard.documentId > 0 && hubRoot.hub !== null
                                && typeof hubRoot.hub.removeDocument === "function"
                            enabled: !hubRoot.hubBusy
                            onClicked: {
                                confirmRemoveDocumentDialog.documentId = resultCard.documentId
                                confirmRemoveDocumentDialog.open()
                            }
                        }
                    }

                    StatusBadge {
                        Layout.fillWidth: true
                        visible: Boolean(modelData.injection_detected)
                        tone: "warning"
                        text: "Bu belgede şüpheli talimat metni bulundu; güvenlik nedeniyle yalnızca içerik olarak gösteriliyor."
                    }
                }
            }
        }

        EmptyState {
            Layout.fillWidth: true
            objectName: "knowledgeHubEmptyResults"
            visible: hubRoot.searchResults.length === 0
            glyph: "search"
            text: searchField.text.trim().length > 0
                ? "Filtrelerle eşleşen sohbet, belge veya görev bulunamadı."
                : "Sohbetlerde, indeksli belgelerde ve görev geçmişinde yerel arama yapmak için yukarıya bir kelime yazın."
        }

        Text {
            Layout.fillWidth: true
            visible: hubRoot.hubStatusText.length > 0
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            text: hubRoot.hubStatusText
            color: theme.muted
            font.pixelSize: theme.fontSmall
        }
    }
}

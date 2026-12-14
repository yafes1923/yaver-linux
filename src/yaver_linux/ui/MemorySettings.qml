import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SurfaceCard {
    id: memRoot
    property bool embedded: false
    Theme { id: theme }
    color: embedded ? "transparent" : theme.surface
    border.color: embedded ? "transparent" : theme.border
    border.width: embedded ? 0 : 1
    implicitHeight: body.implicitHeight + (embedded ? 0 : 36)
    UiDialog {
        id: eraseAll; objectName: "eraseAllMemoryDialog"; parent: Overlay.overlay; anchors.centerIn: parent; modal: true
        property string reviewedRevision: ""
        property int reviewedCount: 0
        onAboutToShow: { reviewedRevision = backend.memory.memoryRevision; reviewedCount = backend.memory.memoryCount }
        title: "Bütün hafıza notları silinsin mi?"
        footer: UiDialogActions {
            ActionButton { text: "Vazgeç"; onClicked: eraseAll.reject() }
            ActionButton { objectName: "confirmClearMemories"; text: "Bütün notları sil"; tone: "danger"; primary: true; enabled: !backend.memory.busy && eraseAll.reviewedRevision === backend.memory.memoryRevision; onClicked: eraseAll.accept() }
        }
        onAccepted: backend.memory.clearMemories()
        Text { width: parent.width; wrapMode: Text.Wrap; text: eraseAll.reviewedCount + " kalıcı hafıza notu silinecek. Bu işlem geri alınamaz. Konuşma geçmişi ayrı kalır."; color: theme.textSecondary }
    }
    UiDialog {
        id: eraseAllHistory; objectName: "eraseAllHistoryDialog"; parent: Overlay.overlay; anchors.centerIn: parent; modal: true
        property string reviewedRevision: ""
        property int reviewedCount: 0
        onAboutToShow: { reviewedRevision = backend.memory.historyRevision; reviewedCount = backend.memory.totalHistoryCount }
        title: "Bütün konuşma geçmişi silinsin mi?"
        footer: UiDialogActions {
            ActionButton { text: "Vazgeç"; onClicked: eraseAllHistory.reject() }
            ActionButton { objectName: "confirmClearHistory"; text: "Bütün konuşma geçmişini sil"; tone: "danger"; primary: true; enabled: !backend.memory.busy && eraseAllHistory.reviewedRevision === backend.memory.historyRevision; onClicked: eraseAllHistory.accept() }
        }
        onAccepted: backend.memory.clearConversations()
        Text { width: parent.width; wrapMode: Text.Wrap; text: eraseAllHistory.reviewedCount + " konuşma kaydı ve iletileri silinecek. Bu işlem geri alınamaz. Kalıcı hafıza notları ayrı kalır."; color: theme.textSecondary }
    }
    UiDialog {
        id: eraseOne; objectName: "eraseOneMemoryDialog"; property string memoryId: ""; parent: Overlay.overlay; anchors.centerIn: parent; modal: true
        title: "Seçilen hafıza notu silinsin mi?"
        footer: UiDialogActions {
            ActionButton { text: "Vazgeç"; onClicked: eraseOne.reject() }
            ActionButton { objectName: "confirmDeleteMemory"; text: "Sil"; tone: "danger"; primary: true; onClicked: eraseOne.accept() }
        }
        onAccepted: backend.memory.deleteMemory(memoryId)
    }
    UiDialog {
        id: eraseHistory; property string chatId: ""; parent: Overlay.overlay; anchors.centerIn: parent; modal: true
        title: "Seçilen konuşma silinsin mi?"
        hasActions: true; destructive: true; confirmText: "Sil"
        onAccepted: backend.deleteConversation(chatId)
    }
    ColumnLayout {
        id: body; anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: memRoot.embedded ? 0 : 18; spacing: 10
        Text { visible: !memRoot.embedded; text: "Hafıza ve konuşma geçmişi"; color: theme.text; font.pixelSize: 18; font.weight: Font.DemiBold }
        Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; text: "Hafıza açıkken uygun ilgi alanı, sistem, tercih ve proje bilgilerini otomatik hatırlarım. Her mesaj kaydedilmez; hassas bilgiler otomatik not olmaz. Kayıtlarını burada düzenleyip silebilirsin." }
        RowLayout {
            UiSearchField { id: query; objectName: "memorySearch"; text: backend.memory.memoryQuery; Layout.fillWidth: true; placeholderText: "Hafıza notlarında ara"; onAccepted: backend.memory.searchMemories(text) }
            ActionButton { text: "Ara"; enabled: !backend.memory.busy; onClicked: backend.memory.searchMemories(query.text) }
            ActionButton { text: "Yeniden dene"; enabled: !backend.memory.busy; onClicked: backend.memory.refresh() }
        }
        ListView {
            objectName: "memoryList"; Layout.fillWidth: true; Layout.preferredHeight: Math.min(180, Math.max(48, contentHeight + 8)); visible: count > 0; clip: true; spacing: 8; model: backend.memory.memories
            ScrollBar.vertical: UiScrollBar {}
            delegate: RowLayout {
                required property var modelData; width: ListView.view.width
                Text { text: modelData.text; textFormat: Text.PlainText; wrapMode: Text.WordWrap; Layout.fillWidth: true; color: theme.textSecondary }
                ActionButton { objectName: "editMemory"; text: "Düzenle"; enabled: !backend.busy; onClicked: { editor.memoryId = modelData.id; editor.text = modelData.text } }
                ActionButton { objectName: "deleteMemory"; text: "Sil"; enabled: !backend.memory.busy && !backend.busy; onClicked: { eraseOne.memoryId = modelData.id; eraseOne.open() } }
            }
        }
        EmptyState { Layout.fillWidth: true; objectName: "emptyMemory"; visible: backend.memory.ready && !backend.memory.busy && backend.memory.memories.length === 0; text: backend.memory.memoryQuery ? "Aramanla eşleşen hafıza notu yok" : "Henüz kayıtlı hafıza yok" }
        RowLayout {
            ActionButton { text: "Önceki 100 not"; enabled: !backend.memory.busy; onClicked: backend.memory.memoryPage(-1) }
            ActionButton { text: "Sonraki 100 not"; enabled: !backend.memory.busy && backend.memory.memories.length === 100; onClicked: backend.memory.memoryPage(1) }
        }
        SettingArea { id: editor; objectName: "memoryEditor"; property string memoryId: ""; Layout.fillWidth: true; Layout.preferredHeight: 72; wrapMode: TextEdit.Wrap; textFormat: TextEdit.PlainText; placeholderText: "Açıkça hatırlamasını istediğin bilgi veya çözülen teknik sorun (en fazla 2000 karakter)" }
        Flow {
            Layout.fillWidth: true; spacing: 8
            ActionButton { objectName: "saveMemory"; text: editor.memoryId ? "Değişikliği kaydet" : "Hafıza notu ekle"; enabled: backend.memory.enabled && !backend.memory.busy && !backend.busy && editor.text.trim().length > 0; onClicked: backend.memory.saveMemory(editor.memoryId, editor.text) }
            ActionButton { text: "Yeni not"; onClicked: { editor.memoryId = ""; editor.text = "" } }
            ActionButton { objectName: "clearAllMemories"; text: "Bütün notları sil"; enabled: !backend.memory.busy && !backend.busy; onClicked: eraseAll.open() }
        }
        Text { objectName: "historyHeader"; text: "Konuşma geçmişi (" + backend.memory.historyCount + " / " + backend.memory.maxConversations + (backend.memory.archivedHistoryCount > 0 ? " · " + backend.memory.archivedHistoryCount + " arşivde" : "") + ")"; color: theme.text; font.pixelSize: 17 }
        Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12; text: "En fazla " + backend.memory.maxConversations + " konuşma saklanır; 51. konuşma kaydedildiğinde en eski konuşma silinmez, arşive alınır; arşivdekiler aramada bulunur ve açılabilir. Konuşma içindeki mesaj sayısı sınırlandırılmaz." }
        RowLayout {
            Layout.fillWidth: true
            UiSearchField { id: historySearchField; objectName: "settingsHistorySearch"; Layout.fillWidth: true; placeholderText: "Konuşma geçmişinde ara (arşivdekiler dahil)"; onAccepted: backend.memory.searchHistory(text) }
            ActionButton { objectName: "settingsHistorySearchButton"; text: "Geçmişte ara"; enabled: !backend.memory.busy; onClicked: backend.memory.searchHistory(historySearchField.text) }
        }
        Text { objectName: "emptyHistory"; visible: backend.memory.ready && !backend.memory.busy && backend.memory.conversations.length === 0; text: "Gösterilecek konuşma kaydı yok"; color: theme.muted }
        ListView {
            objectName: "settingsHistoryList"; Layout.fillWidth: true; Layout.preferredHeight: 180; clip: true; spacing: 8; model: backend.memory.conversations
            ScrollBar.vertical: UiScrollBar {}
            delegate: RowLayout {
                required property var modelData; width: ListView.view.width
                Text { Layout.fillWidth: true; textFormat: Text.PlainText; elide: Text.ElideRight; text: (modelData.archived ? "Arşivde · " : "") + modelData.title; color: theme.textSecondary }
                ActionButton { text: "Aç"; enabled: !backend.busy && !backend.memory.busy; onClicked: backend.openConversation(modelData.id) }
                ActionButton { text: "Sil"; enabled: !backend.busy && !backend.memory.busy; onClicked: { eraseHistory.chatId=modelData.id; eraseHistory.open() } }
            }
        }
        RowLayout {
            ActionButton { text: "Önceki konuşmalar"; enabled: !backend.memory.busy; onClicked: backend.memory.historyPage(-1) }
            ActionButton { text: "Sonraki konuşmalar"; enabled: !backend.memory.busy && backend.memory.conversations.length === backend.memory.maxConversations && backend.memory.historyCount > backend.memory.maxConversations; onClicked: backend.memory.historyPage(1) }
            ActionButton { objectName: "clearAllHistory"; text: "Bütün konuşma geçmişini sil"; enabled: !backend.memory.busy && !backend.busy; onClicked: eraseAllHistory.open() }
        }
        Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText; text: backend.memory.status; color: theme.muted }
    }
}

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// "Her şeyi sil": first what would go, then the owner's own press, then the proof. Nothing here is a tool of the assistant.
Rectangle {
    id: card
    objectName: "wipeCard"
    property var bridge: null
    readonly property var plan: bridge ? bridge.wipePlan : ({})
    readonly property var groups: plan && plan.groups ? plan.groups : []
    readonly property bool shown: groups.length > 0 || Boolean(plan && plan.nothing)
    radius: theme.radiusControl; color: theme.surface; border.color: theme.borderSubtle
    implicitHeight: column.implicitHeight + 24
    Theme { id: theme }

    function size(bytes) {
        return bytes >= 1048576 ? (bytes / 1048576).toFixed(1).replace(".", ",") + " MB" : Math.ceil(bytes / 1024) + " KB"
    }

    UiDialog {
        id: confirm
        objectName: "confirmWipeDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        title: "Her şey silinsin mi?"
        glyph: "trash"; tone: "warning"
        onOpened: understood.checked = false
        footer: UiDialogActions {
            ActionButton { objectName: "keepEverythingBtn"; text: "Vazgeç"; onClicked: confirm.reject() }
            ActionButton {
                objectName: "confirmWipeBtn"
                text: "Sil ve Yaver'i yeniden aç"
                tone: "danger"; primary: true; consent: true
                enabled: understood.checked
                onClicked: confirm.accept()
            }
        }
        onAccepted: if (card.bridge) card.bridge.confirmWipe(filesToo.checked)
        ColumnLayout {
            width: parent ? parent.width : 420
            spacing: 10
            Text {
                Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                color: theme.textSecondary; font.pixelSize: theme.fontBody
                text: "Sohbetlerin, notların, görevlerin, öğrenilenler, günlükler, arşiv ve yedek kopyaları silinir"
                    + (filesToo.checked ? "; Yaver'in ürettiği dosyalar ve karantinadakiler de." : ".")
                    + " Yaver kapanır, siler, sonucu denetler ve yeniden açılır."
            }
            UiCheck { id: understood; objectName: "wipeUnderstood"; Layout.fillWidth: true; text: "Bunun geri alınamayacağını biliyorum" }
        }
    }

    ColumnLayout {
        id: column
        anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 12
        spacing: 8
        Text { text: "Her şeyi sil"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
        Text {
            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
            color: theme.muted; font.pixelSize: theme.fontSmall
            text: "Yaver'in tuttuğu bütün kayıtları ve arşivleri siler. Önce neyin silineceğini gösterir; onayın olmadan hiçbir şey silinmez."
        }
        Text {
            objectName: "wipeResult"
            visible: text.length > 0
            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
            color: card.bridge && card.bridge.wipeOk ? theme.success : theme.warning; font.pixelSize: theme.fontSmall
            text: card.bridge ? card.bridge.wipeStatus : ""
        }
        Repeater {
            model: card.groups
            delegate: RowLayout {
                id: row
                required property var modelData
                required property int index
                objectName: "wipeGroup_" + modelData.id
                Layout.fillWidth: true
                visible: !modelData.optional
                spacing: 8
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    color: theme.text; font.pixelSize: theme.fontSmall
                    text: row.modelData.title
                }
                Text {
                    textFormat: Text.PlainText; color: theme.textSecondary; font.pixelSize: theme.fontSmall
                    text: (row.modelData.rows > 0 ? row.modelData.rows + " kayıt · " : "") + card.size(row.modelData.bytes)
                }
            }
        }
        UiCheck {
            id: filesToo
            objectName: "wipeFilesToo"
            readonly property var group: card.groups.filter(function(g) { return g.optional })[0]
            visible: group !== undefined
            onVisibleChanged: if (!visible) checked = false
            Layout.fillWidth: true
            text: group ? group.title + " da silinsin (" + group.files + " dosya, " + card.size(group.bytes) + ")" : ""
        }
        Text {
            objectName: "wipeStays"
            visible: card.shown
            Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
            color: theme.muted; font.pixelSize: 12; lineHeight: 1.3
            text: "Kalanlar: " + (card.plan && card.plan.stays ? card.plan.stays.join("; ") : "")
                + ". Koyduğun yasaklar da kalır (" + Number(card.plan ? card.plan.bans || 0 : 0) + "); onları yukarıdaki listeden tek tek kaldırırsın."
                + (card.plan && card.plan.unknown && card.plan.unknown.length > 0
                    ? " Yaver'in tanımadığı " + card.plan.unknown.length + " dosya da silinmez: " + card.plan.unknown.slice(0, 3).join(", ") + (card.plan.unknown.length > 3 ? "…" : "") + "." : "")
                + " Belgelerin ve Yaver dışındaki dosyaların değişmez. Sistem anlık görüntüsü (Snapper gibi) alıyorsan eski kopyalar orada kalabilir; buluta gönderilmiş olanlar da buradan silinmez."
        }
        Flow {
            Layout.fillWidth: true; spacing: 8
            ActionButton {
                objectName: "showWipePlanBtn"
                text: card.shown ? "Yeniden say" : "Silinecekleri göster"
                quiet: card.shown
                onClicked: if (card.bridge) card.bridge.loadWipePlan()
            }
            ActionButton {
                objectName: "wipeBtn"
                visible: card.groups.length > 0
                text: "Her şeyi sil…"
                tone: "danger"; consent: true
                onClicked: confirm.open()
            }
        }
    }
}

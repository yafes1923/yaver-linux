import QtQuick
import QtQuick.Layouts

// Part of HealthSecurityPage; "root" and "theme" are that page's.
UiScrollView {
    id: hScroll
    ColumnLayout {
        width: hScroll.availableWidth - 4
        spacing: 10
        EmptyState {
            Layout.fillWidth: true
            visible: root.byDomain(root.activeIssues, "health").length === 0
            glyph: "check"
            text: root.scanned ? "Ölçülen sağlık alanlarında aktif sorun yok." : "Henüz tarama yapılmadı."
        }
        ActionButton {
            objectName: "dismissAllIssues_health"
            Layout.alignment: Qt.AlignRight
            compact: true; quiet: true
            visible: root.byDomain(root.activeIssues, "health").length > 1
            enabled: !backend.automation.busy
            text: "Tümünü kaldır (" + root.byDomain(root.activeIssues, "health").length + ")"
            hint: "Yalnızca bu sekmedeki uyarıları kapatır; kritik uyarı varsa önce onay ister. Dosya silmez, programa izin vermez; kötüleşen veya yeni olaylar yeniden gösterilir."
            onClicked: root.requestDismissAll("health")
        }
        Repeater {
            model: root.byDomain(root.activeIssues, "health")
            delegate: IssueCard { required property var modelData; issue: modelData }
        }
        Text {
            visible: root.byDomain(root.ackIssues, "health").length > 0 || root.byDomain(root.resolvedIssues, "health").length > 0
            text: "Çözülen ve doğrulanan kayıtlar Sağlık Geçmişi sekmesinde saklanır."
            color: theme.subtle; font.pixelSize: 11
        }
        Item { Layout.preferredHeight: 6 }
    }
}

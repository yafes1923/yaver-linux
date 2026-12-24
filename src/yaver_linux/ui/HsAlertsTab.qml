import QtQuick
import QtQuick.Layouts

// Part of HealthSecurityPage; "root" and "theme" are that page's.
UiScrollView {
    id: sScroll
    ColumnLayout {
        width: sScroll.availableWidth - 4
        spacing: 10
        EmptyState {
            Layout.fillWidth: true
            visible: root.byDomain(root.activeIssues, "security").length === 0
            glyph: "shield"
            text: root.scanned ? "Ölçülen güvenlik alanlarında aktif uyarı yok." : "Henüz tarama yapılmadı."
        }
        ActionButton {
            objectName: "dismissAllIssues_security"
            Layout.alignment: Qt.AlignRight
            compact: true; quiet: true
            visible: root.byDomain(root.activeIssues, "security").length > 1
            enabled: !backend.automation.busy
            text: "Tümünü kaldır (" + root.byDomain(root.activeIssues, "security").length + ")"
            hint: "Yalnızca bu sekmedeki uyarıları kapatır; kritik uyarı varsa önce onay ister. Dosya silmez, programa izin vermez; kötüleşen veya yeni olaylar yeniden gösterilir."
            onClicked: root.requestDismissAll("security")
        }
        Repeater {
            model: root.byDomain(root.activeIssues, "security")
            delegate: IssueCard { required property var modelData; issue: modelData }
        }
        Text {
            visible: root.byDomain(root.ackIssues, "security").length > 0 || root.byDomain(root.resolvedIssues, "security").length > 0
            text: "Çözülen ve doğrulanan kayıtlar Olay Geçmişi sekmesinde saklanır."
            color: theme.subtle; font.pixelSize: 12
        }
        Item { Layout.preferredHeight: 6 }
    }
}

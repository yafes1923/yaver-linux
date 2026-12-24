import QtQuick
import QtQuick.Layouts
import QtQuick.Controls

ColumnLayout {
    id: root
    Theme { id: theme }
    property bool compactHeader: false
    readonly property var quota: backend.network.budget.status
    readonly property var serperQuota: backend.network.serperBudget.status
    readonly property bool automatic: backend.network.searchRoutingMode === "auto"
    readonly property string primaryLabel: backend.network.mainSearchProviderLabel
    readonly property string routingText: automatic
        ? "Arama: Otomatik" + (primaryLabel ? " · Ana: " + primaryLabel : "")
        : "Arama: Manuel" + (primaryLabel ? " · " + primaryLabel : "")
    readonly property string researchState: {
        if (backend.network.searchBusy) return "Araştırılıyor…"
        var error = backend.network.errorCategory
        if (error === "rate_limit") return "Sağlayıcı hız sınırı"
        if (error === "auth" || error === "forbidden") return "Erişim doğrulanamadı"
        if (["quota", "quota_daily", "quota_monthly"].includes(error)) return "Sağlayıcının kotası doldu"
        return ""
    }
    readonly property string modelBadgeText: !backend.authenticated
        ? "Model kapalı"
        : backend.modelAvailable
            ? "Model bağlı"
            : (backend.modelWarning.length > 0 ? "Model erişilemiyor" : "Model bekleniyor")
    spacing: 6

    Item {
        implicitWidth: panel.implicitWidth
        implicitHeight: panel.implicitHeight

        ActionButton {
            id: panel
            objectName: "researchStatusPanel"
            glyph: "search"
            quiet: true
            compact: root.compactHeader
            implicitHeight: 34
            text: root.compactHeader ? "Durum" : (root.modelBadgeText + " · " + root.routingText)
            Accessible.description: "Model bağlantısı, arama yolu ve kota ayrıntıları"
            onClicked: {
                if (details.visible) details.close()
                else details.open()
            }
        }
    }

    // Anchored dropdown directly underneath the "Durum" button
    UiPopup {
        id: details
        objectName: "researchStatusDetails"
        parent: Overlay.overlay
        width: Math.min(290, parent ? parent.width - 16 : 290)
        function syncAnchor() {
            if (!parent) return
            var pt = panel.mapToItem(parent, 0, 0)
            var targetX = pt.x + panel.width - width
            x = Math.max(8, Math.min(parent.width - width - 8, targetX))
            var below = pt.y + panel.height + 4
            y = (below + implicitHeight <= parent.height - 8) ? below : Math.max(8, pt.y - implicitHeight - 4)
        }
        onAboutToShow: syncAnchor()
        contentItem: ColumnLayout {
            spacing: 7
            Text {
                objectName: "modelConnectionStatus"
                text: backend.providerBadgeText
                color: theme.text
                font.weight: Font.DemiBold
            }
            Text {
                objectName: "modelAvailabilityStatus"
                Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
                text: !backend.authenticated
                    ? "Model erişimi kapalı"
                    : backend.modelAvailable
                        ? "Model hazır · " + backend.selectedModelLabel
                        : (backend.modelWarning.length > 0 ? "Seçili model kullanılamıyor" : "Model listesi bekleniyor")
                color: backend.modelWarning.length > 0 ? theme.danger : theme.muted
            }
            Text {
                objectName: "activeSearchProviderStatus"
                Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
                text: root.routingText + (root.automatic && !root.primaryLabel ? " · Etkin ana sağlayıcı yok" : "")
                color: theme.muted
            }
            Text {
                Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
                objectName: "lastResearchRouteStatus"
                visible: text.length > 0
                text: backend.network.lastResearchRoute ? "Son araştırma · " + backend.network.lastResearchRoute : ""
                color: theme.muted
            }
            Text {
                objectName: "researchActivityStatus"
                Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
                visible: text.length > 0
                text: root.researchState
                color: backend.network.errorCategory ? theme.danger : theme.text
            }
            Text {
                visible: backend.integrations.serperConfigured || root.serperQuota.known
                Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
                text: "Serper (yerel) · Kullanılan " + (root.serperQuota.used || 0) + " · Kalan " + (root.serperQuota.remaining !== undefined ? root.serperQuota.remaining : 2500) + "/" + (root.serperQuota.total || 2500)
                color: theme.muted
            }
            Text {
                visible: backend.integrations.exaConfigured
                Layout.fillWidth: true; wrapMode: Text.Wrap
                text: "Exa · Bu ay " + backend.network.exaUsage.requests + " istek (yerel)"
                color: theme.muted
            }
            Text {
                visible: backend.integrations.tavilyConfigured
                Layout.fillWidth: true; wrapMode: Text.Wrap
                text: "Tavily · " + backend.network.tavilyUsage.used + "/1000 kredi (yerel)"
                color: theme.muted
            }
            Text {
                objectName: "braveBudgetStatus"
                visible: root.quota.known
                Layout.fillWidth: true; wrapMode: Text.Wrap
                text: "Brave · Günlük " + root.quota.daily + " · Aylık " + root.quota.monthly
                color: theme.muted
            }
            Text {
                objectName: "quotaRenewal"
                visible: root.quota.known
                Layout.fillWidth: true; wrapMode: Text.Wrap
                text: root.quota.renewal ? "Brave kota yenilenmesi · " + root.quota.renewal : "Kota yenilenme bilgisi yok"
                color: theme.muted
            }
            Text {
                Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
                text: "Bilgi deposu · " + (backend.backgroundResearch.lastUpdate.length > 0 ? backend.backgroundResearch.lastUpdate : backend.backgroundResearch.status)
                color: theme.muted
            }
        }
    }
}

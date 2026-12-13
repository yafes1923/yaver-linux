import QtQuick
import QtQuick.Layouts
import QtQuick.Controls

ColumnLayout {
    id: root
    Theme { id: theme }
    property bool compactPanel: false
    property bool compactHeader: false
    property bool inlineExpanded: false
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
        Layout.fillWidth: root.compactPanel
        implicitWidth: panel.implicitWidth
        implicitHeight: panel.implicitHeight

        ActionButton {
            id: panel
            objectName: "researchStatusPanel"
            anchors.horizontalCenter: root.compactPanel ? parent.horizontalCenter : undefined
            glyph: root.compactPanel ? "" : "search"
            quiet: true
            compact: root.compactPanel || root.compactHeader
            implicitHeight: root.compactPanel ? 24 : 34
            text: root.compactPanel
                ? (root.inlineExpanded ? "Ayrıntılar ▴" : "Ayrıntılar ▾")
                : (root.compactHeader ? "Durum" : (root.modelBadgeText + " · " + root.routingText))
            Accessible.description: "Model bağlantısı, arama yolu ve kota ayrıntıları"
            onClicked: {
                if (root.compactPanel) {
                    root.inlineExpanded = !root.inlineExpanded
                } else {
                    if (details.visible) details.close()
                    else details.open()
                }
            }
        }
    }

    // Inline details card directly underneath the "Ayrıntılar" button INSIDE the right Yaver panel
    Rectangle {
        id: inlineDetails
        objectName: root.compactPanel ? "researchStatusDetails" : "researchStatusInlineUnused"
        visible: root.compactPanel && root.inlineExpanded
        Layout.fillWidth: true
        implicitHeight: visible ? Math.min(230, inlineCol.implicitHeight + 16) : 0
        radius: 10
        color: theme.surface
        border.color: theme.border
        clip: true

        Flickable {
            anchors.fill: parent
            anchors.margins: 8
            contentWidth: width
            contentHeight: inlineCol.implicitHeight
            clip: true
            boundsBehavior: Flickable.StopAtBounds

            ColumnLayout {
                id: inlineCol
                width: parent.width
                spacing: 5
                Text {
                    visible: backend.integrations.serperConfigured || root.serperQuota.known
                    Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
                    font.pixelSize: 10; color: theme.textSecondary
                    text: "Serper · Kalan " + (root.serperQuota.remaining !== undefined ? root.serperQuota.remaining : 2500) + "/" + (root.serperQuota.total || 2500)
                }
                Text {
                    visible: backend.integrations.exaConfigured
                    Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
                    font.pixelSize: 10; color: theme.textSecondary
                    text: "Exa · Bu ay " + backend.network.exaUsage.requests + " istek"
                }
                Text {
                    visible: backend.integrations.tavilyConfigured
                    Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
                    font.pixelSize: 10; color: theme.textSecondary
                    text: "Tavily · " + backend.network.tavilyUsage.used + "/1000 kredi"
                }
                Text {
                    visible: root.quota.known
                    Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
                    font.pixelSize: 10; color: theme.textSecondary
                    text: "Brave · Gün " + root.quota.daily + " · Ay " + root.quota.monthly
                }
                Text {
                    Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
                    font.pixelSize: 10; color: theme.muted
                    text: "Bilgi deposu · " + (backend.backgroundResearch.lastUpdate.length > 0 ? backend.backgroundResearch.lastUpdate : backend.backgroundResearch.status)
                }
                Text {
                    visible: backend.backgroundResearch.aiModelsSummary.length > 0
                    Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
                    font.pixelSize: 10; color: theme.muted
                    text: "AA · " + backend.backgroundResearch.aiModelsSummary
                }
                Text {
                    visible: backend.network.lastResearchRoute.length > 0
                    Layout.fillWidth: true; wrapMode: Text.Wrap; textFormat: Text.PlainText
                    font.pixelSize: 10; color: theme.subtle
                    text: "Son rota · " + backend.network.lastResearchRoute
                }
            }
        }
    }

    // Anchored dropdown directly underneath the "Durum" button when right panel is closed
    UiPopup {
        id: details
        objectName: root.compactPanel ? "researchStatusPopupUnused" : "researchStatusDetails"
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

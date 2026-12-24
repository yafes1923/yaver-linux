import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SurfaceCard {
    id: panelRoot
    objectName: "privacyRollbackPanel"

    // Can be embedded directly inside SettingsPage.qml (Gizlilik ve Güvenlik) or LogsPage.qml.
    property bool embedded: false
    // Optional explicit controller/bridge override; falls back to `backend.privacyRollback` or `backend`.
    property var panelController: null
    property int activeTab: 0
    property var privacySummaryOverride: null
    property var rollbackEntriesOverride: null
    property string statusMessageOverride: ""

    readonly property var host: panelController !== null
        ? panelController
        : (typeof backend !== "undefined" && backend !== null
            ? (typeof backend.privacyRollback !== "undefined" && backend.privacyRollback !== null
                ? backend.privacyRollback
                : backend)
            : null)

    // Signals allow parent pages (SettingsPage.qml / LogsPage.qml) to observe or intercept actions.
    signal refreshRequested()
    signal revokePermissionRequested(string permId)
    signal cleanupRequested(string actionId)
    signal rollbackRequested(string txId, bool approved, bool allowOverwriteExternal)

    Theme { id: theme }

    readonly property var effectiveSummary: privacySummaryOverride !== null
        ? privacySummaryOverride
        : ((host !== null && typeof host.privacySummary !== "undefined" && host.privacySummary)
            ? host.privacySummary
            : ({
                connected_providers: [],
                local_only_data: [],
                external_data_categories: {
                    any_external_provider_active: false,
                    honest_summary_tr: "Gizlilik özeti yükleniyor…",
                    can_be_sent: [],
                    never_sent: []
                },
                permissions: [],
                sharing_preferences: { items: [] },
                retention_policies: {
                    conversation_count: 0,
                    memory_note_count: 0,
                    event_log_count: 0,
                    cache_display: "0 B",
                    quarantine_display: "0 B",
                    rollback_display: "0 B",
                    cleanup_actions: []
                }
            }))

    readonly property var connectedProviders: (effectiveSummary && effectiveSummary.connected_providers) ? effectiveSummary.connected_providers : []
    readonly property var localOnlyData: (effectiveSummary && effectiveSummary.local_only_data) ? effectiveSummary.local_only_data : []
    readonly property var externalCategories: (effectiveSummary && effectiveSummary.external_data_categories)
        ? effectiveSummary.external_data_categories
        : ({ honest_summary_tr: "", can_be_sent: [], never_sent: [] })
    readonly property var externalCanBeSent: (externalCategories && externalCategories.can_be_sent) ? externalCategories.can_be_sent : []
    readonly property var externalNeverSent: (externalCategories && externalCategories.never_sent) ? externalCategories.never_sent : []
    readonly property var permissionItems: (effectiveSummary && effectiveSummary.permissions) ? effectiveSummary.permissions : []
    readonly property var sharingPrefItems: (effectiveSummary && effectiveSummary.sharing_preferences && effectiveSummary.sharing_preferences.items)
        ? effectiveSummary.sharing_preferences.items
        : []
    readonly property var retentionInfo: (effectiveSummary && effectiveSummary.retention_policies)
        ? effectiveSummary.retention_policies
        : ({ conversation_count: 0, memory_note_count: 0, event_log_count: 0, cache_display: "0 B", quarantine_display: "0 B", rollback_display: "0 B", cleanup_actions: [] })
    readonly property var cleanupActions: (retentionInfo && retentionInfo.cleanup_actions) ? retentionInfo.cleanup_actions : []

    readonly property var effectiveRollbacks: rollbackEntriesOverride !== null
        ? rollbackEntriesOverride
        : ((host !== null && typeof host.rollbackEntries !== "undefined" && host.rollbackEntries)
            ? host.rollbackEntries
            : [])

    readonly property string statusBannerText: statusMessageOverride.length > 0
        ? statusMessageOverride
        : ((host !== null && typeof host.privacyRollbackStatus !== "undefined" && host.privacyRollbackStatus)
            ? String(host.privacyRollbackStatus)
            : "")

    readonly property int rollbackActionableCount: {
        var n = 0
        for (var i = 0; i < effectiveRollbacks.length; i++) {
            var it = effectiveRollbacks[i]
            if (it && (it.can_rollback || it.status === "externally_modified"))
                n += 1
        }
        return n
    }

    color: embedded ? "transparent" : theme.surface
    border.color: embedded ? "transparent" : theme.border
    border.width: embedded ? 0 : 1
    implicitHeight: mainColumn.implicitHeight + (embedded ? 0 : 32)

    function _str(val, fallback) {
        if (val === undefined || val === null)
            return fallback || ""
        var s = String(val)
        return s.length > 0 ? s : (fallback || "")
    }

    function _rollbackTone(entry) {
        if (!entry) return "cancelled"
        if (!entry.reversible || entry.status === "irreversible") return "cancelled"
        if (entry.status === "rolled_back") return "success"
        if (entry.status === "backup_missing") return "error"
        if (entry.status === "externally_modified") return "warning"
        if (entry.requires_explicit_approval) return "root"
        return "info"
    }

    function triggerRefresh() {
        refreshRequested()
        if (host !== null && typeof host.refreshPrivacyRollback === "function")
            host.refreshPrivacyRollback()
    }

    function openRevokeDialog(perm) {
        if (!perm) return
        confirmRevokeDialog.targetPermId = _str(perm.id, "")
        confirmRevokeDialog.targetTitle = _str(perm.title_tr, "İzni İptal Et")
        confirmRevokeDialog.targetWarning = _str(perm.revoke_warning_tr, "Bu izin iptal edilecek.")
        confirmRevokeDialog.confirmLabel = _str(perm.revoke_label_tr, "İzni İptal Et")
        confirmRevokeDialog.open()
    }

    function executeRevoke(permId) {
        if (!permId) return
        revokePermissionRequested(permId)
        if (host !== null && typeof host.revokePrivacyPermission === "function")
            host.revokePrivacyPermission(permId)
    }

    function openCleanupDialog(action) {
        if (!action) return
        confirmCleanupDialog.targetActionId = _str(action.id, "")
        confirmCleanupDialog.targetTitle = _str(action.title_tr, "Temizleme işlemi")
        confirmCleanupDialog.targetDetail = _str(action.detail_tr, "")
        confirmCleanupDialog.open()
    }

    function executeCleanup(actionId) {
        if (!actionId) return
        cleanupRequested(actionId)
        if (host !== null && typeof host.runPrivacyCleanup === "function")
            host.runPrivacyCleanup(actionId)
    }

    function openRollbackDialog(entry) {
        if (!entry || !entry.reversible) return
        confirmRollbackDialog.targetTxId = _str(entry.tx_id, "")
        confirmRollbackDialog.targetTitle = _str(entry.title_tr, "Geri Alma")
        confirmRollbackDialog.targetPath = _str(entry.path_masked, "")
        confirmRollbackDialog.requiresApproval = Boolean(entry.requires_explicit_approval)
        confirmRollbackDialog.externalModified = Boolean(entry.external_modification_detected)
        confirmRollbackDialog.warningText = _str(entry.warning_tr, "")
        overwriteConfirmCheck.checked = false
        confirmRollbackDialog.open()
    }

    function executeRollback(txId, approved, allowOverwriteExternal) {
        if (!txId) return
        rollbackRequested(txId, Boolean(approved), Boolean(allowOverwriteExternal))
        if (host !== null && typeof host.rollbackEntry === "function")
            host.rollbackEntry(txId, Boolean(approved), Boolean(allowOverwriteExternal))
    }

    // ---- Confirmation Dialogs ----

    UiDialog {
        id: confirmRevokeDialog
        objectName: "confirmRevokePermissionDialog"
        property string targetPermId: ""
        property string targetTitle: ""
        property string targetWarning: ""
        property string confirmLabel: "İzni İptal Et"
        parent: Overlay.overlay
        anchors.centerIn: parent
        title: targetTitle.length > 0 ? targetTitle : "İzni İptal Et"
        glyph: "shield"
        tone: "warning"
        footer: UiDialogActions {
            ActionButton { text: "Vazgeç"; onClicked: confirmRevokeDialog.reject() }
            ActionButton {
                objectName: "confirmRevokeActionBtn"
                text: confirmRevokeDialog.confirmLabel
                tone: "danger"
                primary: true
                consent: true
                onClicked: confirmRevokeDialog.accept()
            }
        }
        onAccepted: panelRoot.executeRevoke(targetPermId)
        Text {
            width: parent ? parent.width : 420
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            color: theme.textSecondary
            font.pixelSize: theme.fontBody
            text: confirmRevokeDialog.targetWarning
        }
    }

    UiDialog {
        id: confirmCleanupDialog
        objectName: "confirmCleanupActionDialog"
        property string targetActionId: ""
        property string targetTitle: ""
        property string targetDetail: ""
        parent: Overlay.overlay
        anchors.centerIn: parent
        title: targetTitle.length > 0 ? targetTitle : "Veri Temizleme"
        glyph: "trash"
        tone: "warning"
        footer: UiDialogActions {
            ActionButton { text: "Vazgeç"; onClicked: confirmCleanupDialog.reject() }
            ActionButton {
                objectName: "confirmCleanupActionBtn"
                text: "Onayla ve Temizle"
                tone: "danger"
                primary: true
                consent: true
                onClicked: confirmCleanupDialog.accept()
            }
        }
        onAccepted: panelRoot.executeCleanup(targetActionId)
        Text {
            width: parent ? parent.width : 420
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            color: theme.textSecondary
            font.pixelSize: theme.fontBody
            text: confirmCleanupDialog.targetDetail
        }
    }

    UiDialog {
        id: confirmRollbackDialog
        objectName: "confirmRollbackEntryDialog"
        property string targetTxId: ""
        property string targetTitle: ""
        property string targetPath: ""
        property bool requiresApproval: false
        property bool externalModified: false
        property string warningText: ""
        parent: Overlay.overlay
        anchors.centerIn: parent
        title: externalModified
            ? "Sonradan Değiştirilmiş Dosya Geri Alınsın mı?"
            : (requiresApproval ? "Kritik Sistem/Yapılandırma Geri Yükleme Onayı" : "Değişiklik Geri Alınsın mı?")
        glyph: externalModified ? "alert" : "shield"
        tone: externalModified ? "error" : (requiresApproval ? "root" : "warning")
        footer: UiDialogActions {
            ActionButton { text: "Vazgeç"; onClicked: confirmRollbackDialog.reject() }
            ActionButton {
                objectName: "confirmRollbackActionBtn"
                text: confirmRollbackDialog.externalModified
                    ? "Yine de Üstüne Yaz ve Geri Al"
                    : (confirmRollbackDialog.requiresApproval ? "Onayla ve Geri Yükle" : "Geri Al")
                tone: confirmRollbackDialog.externalModified
                    ? "danger"
                    : (confirmRollbackDialog.requiresApproval ? "root" : "")
                primary: true
                consent: true
                enabled: !confirmRollbackDialog.externalModified || overwriteConfirmCheck.checked
                onClicked: confirmRollbackDialog.accept()
            }
        }
        onAccepted: panelRoot.executeRollback(
            targetTxId,
            requiresApproval,
            externalModified && overwriteConfirmCheck.checked
        )
        ColumnLayout {
            width: parent ? parent.width : 440
            spacing: 10
            Text {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                color: theme.text
                font.pixelSize: theme.fontBody
                font.weight: Font.DemiBold
                text: confirmRollbackDialog.targetTitle
            }
            Text {
                visible: confirmRollbackDialog.targetPath.length > 0
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                color: theme.muted
                font.pixelSize: theme.fontSmall
                text: "Hedef: " + confirmRollbackDialog.targetPath
            }
            Rectangle {
                visible: confirmRollbackDialog.warningText.length > 0 || confirmRollbackDialog.requiresApproval || confirmRollbackDialog.externalModified
                Layout.fillWidth: true
                radius: theme.radiusControl
                color: confirmRollbackDialog.externalModified ? theme.dangerBg : theme.surfaceAlt
                border.color: confirmRollbackDialog.externalModified ? theme.dangerBorder : theme.border
                implicitHeight: dlgWarnText.implicitHeight + 18
                Text {
                    id: dlgWarnText
                    anchors.fill: parent
                    anchors.margins: 9
                    wrapMode: Text.WordWrap
                    textFormat: Text.PlainText
                    color: confirmRollbackDialog.externalModified ? theme.danger : theme.warning
                    font.pixelSize: theme.fontSmall
                    text: confirmRollbackDialog.externalModified
                        ? "Uyarı: Bu dosya Yaver'in işleminden sonra kullanıcı veya başka bir program tarafından değiştirilmiş. Devam ederseniz sonradan yapılan değişiklikler silinir."
                        : (confirmRollbackDialog.requiresApproval
                            ? "Kritik sistem/yapılandırma dosyası geri yüklenecek. Gerekli durumlarda sistem yetkilendirmesi (Polkit) istenir ve SHA-256 doğrulaması yapılır."
                            : confirmRollbackDialog.warningText)
                }
            }
            UiCheck {
                id: overwriteConfirmCheck
                objectName: "rollbackOverwriteConfirmCheck"
                visible: confirmRollbackDialog.externalModified
                text: "Sonradan yapılan değişikliklerin üstüne yazılmasını açıkça onaylıyorum"
                checked: false
            }
        }
    }

    // ---- Main Content ----

    ColumnLayout {
        id: mainColumn
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: panelRoot.embedded ? 0 : 16
        spacing: 14

        // Header + 2-tab switcher
        RowLayout {
            Layout.fillWidth: true
            spacing: 10

            LineIcon {
                Layout.preferredWidth: 20
                Layout.preferredHeight: 20
                kind: panelRoot.activeTab === 0 ? "shield" : "refresh"
                ink: theme.accent
            }
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                Text {
                    Layout.fillWidth: true
                    text: "Gizlilik Merkezi ve Güvenli Geri Alma"
                    color: theme.text
                    textFormat: Text.PlainText
                    font.pixelSize: 18
                    font.weight: Font.DemiBold
                    wrapMode: Text.WordWrap
                }
                Text {
                    Layout.fillWidth: true
                    text: "Gerçek veri akışı şeffaflığı, izin denetimi ve SHA-256 doğrulamalı güvenli geri yükleme"
                    color: theme.muted
                    textFormat: Text.PlainText
                    font.pixelSize: theme.fontSmall
                    wrapMode: Text.WordWrap
                }
            }
            ActionButton {
                objectName: "privacyRollbackRefreshBtn"
                text: "Yenile"
                glyph: "refresh"
                compact: true
                quiet: true
                onClicked: panelRoot.triggerRefresh()
            }
        }

        // Tab Bar
        Flow {
            Layout.fillWidth: true
            spacing: 8
            ActionButton {
                objectName: "privacyCenterTabBtn"
                text: "Gizlilik Merkezi"
                glyph: "lock"
                compact: true
                selected: panelRoot.activeTab === 0
                onClicked: panelRoot.activeTab = 0
            }
            ActionButton {
                objectName: "rollbackManagerTabBtn"
                text: panelRoot.rollbackActionableCount > 0
                    ? ("Güvenli Geri Alma (" + panelRoot.rollbackActionableCount + ")")
                    : "Güvenli Geri Alma"
                glyph: "refresh"
                compact: true
                selected: panelRoot.activeTab === 1
                onClicked: panelRoot.activeTab = 1
            }
        }

        // Optional status message banner
        Rectangle {
            objectName: "privacyRollbackStatusBanner"
            visible: panelRoot.statusBannerText.length > 0
            Layout.fillWidth: true
            radius: theme.radiusControl
            color: theme.surfaceAlt
            border.color: theme.accentBorder
            implicitHeight: statusTextItem.implicitHeight + 16
            Text {
                id: statusTextItem
                anchors.fill: parent
                anchors.margins: 8
                text: panelRoot.statusBannerText
                textFormat: Text.PlainText
                wrapMode: Text.WordWrap
                color: theme.info
                font.pixelSize: theme.fontSmall
            }
        }

        // ============================================================
        // TAB 0: GİZLİLİK MERKEZİ
        // ============================================================
        ColumnLayout {
            id: privacyTabColumn
            objectName: "privacyCenterSection"
            visible: panelRoot.activeTab === 0
            Layout.fillWidth: true
            spacing: 12

            // Honest summary banner
            Rectangle {
                Layout.fillWidth: true
                radius: theme.radiusControl
                color: theme.surfaceAlt
                border.color: theme.border
                implicitHeight: honestCol.implicitHeight + 20
                ColumnLayout {
                    id: honestCol
                    anchors.fill: parent
                    anchors.margins: 10
                    spacing: 4
                    Text {
                        text: "Gerçek Veri Akışı Özeti"
                        color: theme.text
                        textFormat: Text.PlainText
                        font.pixelSize: theme.fontBody
                        font.weight: Font.DemiBold
                    }
                    Text {
                        objectName: "honestSummaryText"
                        Layout.fillWidth: true
                        text: panelRoot._str(panelRoot.externalCategories.honest_summary_tr, "")
                        textFormat: Text.PlainText
                        wrapMode: Text.WordWrap
                        color: theme.textSecondary
                        font.pixelSize: theme.fontSmall
                        lineHeight: 1.35
                    }
                }
            }

            // 1. Bağlı Sağlayıcılar
            Rectangle {
                Layout.fillWidth: true
                radius: theme.radius
                color: theme.surfaceAlt
                border.color: theme.border
                implicitHeight: providersCol.implicitHeight + 24
                ColumnLayout {
                    id: providersCol
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 8
                    Text {
                        text: "1. Bağlı Sağlayıcılar ve Servisler"
                        color: theme.text
                        textFormat: Text.PlainText
                        font.pixelSize: 15
                        font.weight: Font.DemiBold
                    }
                    Repeater {
                        model: panelRoot.connectedProviders
                        delegate: Rectangle {
                            required property var modelData
                            required property int index
                            Layout.fillWidth: true
                            radius: theme.radiusControl
                            color: theme.surface
                            border.color: modelData.active ? theme.accentBorder : theme.borderSubtle
                            implicitHeight: provRowCol.implicitHeight + 16
                            ColumnLayout {
                                id: provRowCol
                                anchors.fill: parent
                                anchors.margins: 8
                                spacing: 4
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    Text {
                                        Layout.fillWidth: true
                                        text: panelRoot._str(modelData.name, "")
                                        color: theme.text
                                        textFormat: Text.PlainText
                                        font.pixelSize: theme.fontBody
                                        font.weight: Font.DemiBold
                                        wrapMode: Text.WordWrap
                                    }
                                    StatusBadge {
                                        text: panelRoot._str(modelData.status_tr, "")
                                        tone: modelData.active
                                            ? (modelData.cloud_data_leaves_device ? "info" : "success")
                                            : (modelData.connected ? "pending" : "cancelled")
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: panelRoot._str(modelData.policy_summary_tr, "")
                                    color: theme.muted
                                    textFormat: Text.PlainText
                                    wrapMode: Text.WordWrap
                                    font.pixelSize: theme.fontSmall
                                }
                            }
                        }
                    }
                }
            }

            // 2. Dış Sağlayıcılara Gidebilenler vs Asla Gönderilmeyenler
            GridLayout {
                Layout.fillWidth: true
                columns: panelRoot.width >= 680 ? 2 : 1
                columnSpacing: 10
                rowSpacing: 10

                Rectangle {
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignTop
                    radius: theme.radius
                    color: theme.surfaceAlt
                    border.color: theme.border
                    implicitHeight: sentCol.implicitHeight + 24
                    ColumnLayout {
                        id: sentCol
                        anchors.fill: parent
                        anchors.margins: 12
                        spacing: 6
                        Text {
                            Layout.fillWidth: true
                            text: "Dış Sağlayıcılara Gidebilen Kategoriler"
                            color: theme.warning
                            textFormat: Text.PlainText
                            font.pixelSize: 13
                            font.weight: Font.DemiBold
                            wrapMode: Text.WordWrap
                        }
                        Repeater {
                            model: panelRoot.externalCanBeSent
                            delegate: ColumnLayout {
                                required property var modelData
                                required property int index
                                Layout.fillWidth: true
                                spacing: 2
                                Text {
                                    Layout.fillWidth: true
                                    text: "• " + panelRoot._str(modelData.title_tr, "")
                                    color: theme.text
                                    textFormat: Text.PlainText
                                    wrapMode: Text.WordWrap
                                    font.pixelSize: theme.fontSmall
                                    font.weight: Font.Medium
                                }
                                Text {
                                    Layout.fillWidth: true
                                    Layout.leftMargin: 10
                                    text: panelRoot._str(modelData.when_tr, "")
                                    color: theme.muted
                                    textFormat: Text.PlainText
                                    wrapMode: Text.WordWrap
                                    font.pixelSize: 12
                                }
                            }
                        }
                    }
                }

                Rectangle {
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignTop
                    radius: theme.radius
                    color: theme.surfaceAlt
                    border.color: theme.border
                    implicitHeight: neverCol.implicitHeight + 24
                    ColumnLayout {
                        id: neverCol
                        anchors.fill: parent
                        anchors.margins: 12
                        spacing: 6
                        Text {
                            Layout.fillWidth: true
                            text: "Asla Dışarı Gönderilmeyenler"
                            color: theme.success
                            textFormat: Text.PlainText
                            font.pixelSize: 13
                            font.weight: Font.DemiBold
                            wrapMode: Text.WordWrap
                        }
                        Repeater {
                            model: panelRoot.externalNeverSent
                            delegate: ColumnLayout {
                                required property var modelData
                                required property int index
                                Layout.fillWidth: true
                                spacing: 2
                                Text {
                                    Layout.fillWidth: true
                                    text: "✓ " + panelRoot._str(modelData.title_tr, "")
                                    color: theme.text
                                    textFormat: Text.PlainText
                                    wrapMode: Text.WordWrap
                                    font.pixelSize: theme.fontSmall
                                    font.weight: Font.Medium
                                }
                                Text {
                                    Layout.fillWidth: true
                                    Layout.leftMargin: 12
                                    text: panelRoot._str(modelData.detail_tr, "")
                                    color: theme.muted
                                    textFormat: Text.PlainText
                                    wrapMode: Text.WordWrap
                                    font.pixelSize: 12
                                }
                            }
                        }
                    }
                }
            }

            // 3. Yerelde Kalan Veriler
            Rectangle {
                Layout.fillWidth: true
                radius: theme.radius
                color: theme.surfaceAlt
                border.color: theme.border
                implicitHeight: localCol.implicitHeight + 24
                ColumnLayout {
                    id: localCol
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 8
                    Text {
                        text: "2. Yalnız Bu Cihazda Kalan Veriler"
                        color: theme.text
                        textFormat: Text.PlainText
                        font.pixelSize: 15
                        font.weight: Font.DemiBold
                    }
                    Repeater {
                        model: panelRoot.localOnlyData
                        delegate: Rectangle {
                            required property var modelData
                            required property int index
                            Layout.fillWidth: true
                            radius: theme.radiusControl
                            color: theme.surface
                            border.color: theme.borderSubtle
                            implicitHeight: localRowCol.implicitHeight + 14
                            ColumnLayout {
                                id: localRowCol
                                anchors.fill: parent
                                anchors.margins: 7
                                spacing: 3
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    Text {
                                        Layout.fillWidth: true
                                        text: panelRoot._str(modelData.title_tr, "")
                                        color: theme.text
                                        textFormat: Text.PlainText
                                        font.pixelSize: theme.fontSmall
                                        font.weight: Font.DemiBold
                                        wrapMode: Text.WordWrap
                                    }
                                    Text {
                                        text: panelRoot._str(modelData.size_display, "0 B")
                                        color: theme.info
                                        textFormat: Text.PlainText
                                        font.pixelSize: theme.fontSmall
                                        font.weight: Font.Medium
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: panelRoot._str(modelData.storage_scope_tr, "Yalnız bu cihazda")
                                        + " · " + panelRoot._str(modelData.detail_tr, "")
                                    color: theme.muted
                                    textFormat: Text.PlainText
                                    wrapMode: Text.WordWrap
                                    font.pixelSize: 12
                                }
                            }
                        }
                    }
                }
            }

            // 4. İzin Matrisi ve İzni İptal Et Düğmeleri
            Rectangle {
                Layout.fillWidth: true
                radius: theme.radius
                color: theme.surfaceAlt
                border.color: theme.border
                implicitHeight: permCol.implicitHeight + 24
                ColumnLayout {
                    id: permCol
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 8
                    Text {
                        text: "3. İzin Matrisi ve Hızlı İptal"
                        color: theme.text
                        textFormat: Text.PlainText
                        font.pixelSize: 15
                        font.weight: Font.DemiBold
                    }
                    Repeater {
                        model: panelRoot.permissionItems
                        delegate: Rectangle {
                            required property var modelData
                            required property int index
                            objectName: "permissionCard_" + panelRoot._str(modelData.id, String(index))
                            Layout.fillWidth: true
                            radius: theme.radiusControl
                            color: theme.surface
                            border.color: theme.borderSubtle
                            implicitHeight: pInner.implicitHeight + 16
                            ColumnLayout {
                                id: pInner
                                anchors.fill: parent
                                anchors.margins: 8
                                spacing: 6
                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    ColumnLayout {
                                        Layout.fillWidth: true
                                        spacing: 2
                                        Text {
                                            Layout.fillWidth: true
                                            text: panelRoot._str(modelData.title_tr, "")
                                            color: theme.text
                                            textFormat: Text.PlainText
                                            font.pixelSize: theme.fontBody
                                            font.weight: Font.DemiBold
                                            wrapMode: Text.WordWrap
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: panelRoot._str(modelData.status_tr, "")
                                            color: modelData.active
                                                ? (modelData.risk_level === "high" ? theme.warning : theme.info)
                                                : theme.muted
                                            textFormat: Text.PlainText
                                            wrapMode: Text.WordWrap
                                            font.pixelSize: theme.fontSmall
                                        }
                                    }
                                    ActionButton {
                                        objectName: "revokePermBtn_" + panelRoot._str(modelData.id, String(index))
                                        text: panelRoot._str(modelData.revoke_label_tr, "İzni İptal Et")
                                        compact: true
                                        tone: "danger"
                                        consent: true
                                        enabled: Boolean(modelData.can_revoke)
                                        onClicked: panelRoot.openRevokeDialog(modelData)
                                    }
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: panelRoot._str(modelData.detail_tr, "")
                                    color: theme.muted
                                    textFormat: Text.PlainText
                                    wrapMode: Text.WordWrap
                                    font.pixelSize: 12
                                }
                            }
                        }
                    }
                }
            }

            // 5. Veri Paylaşımı Tercihleri
            Rectangle {
                Layout.fillWidth: true
                radius: theme.radius
                color: theme.surfaceAlt
                border.color: theme.border
                implicitHeight: shareCol.implicitHeight + 24
                ColumnLayout {
                    id: shareCol
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 6
                    Text {
                        text: "4. Veri Paylaşımı Tercihleri (Etkin Ayarlar)"
                        color: theme.text
                        textFormat: Text.PlainText
                        font.pixelSize: 15
                        font.weight: Font.DemiBold
                    }
                    Repeater {
                        model: panelRoot.sharingPrefItems
                        delegate: RowLayout {
                            required property var modelData
                            required property int index
                            Layout.fillWidth: true
                            spacing: 8
                            Text {
                                Layout.fillWidth: true
                                text: panelRoot._str(modelData.label_tr, "")
                                color: theme.textSecondary
                                textFormat: Text.PlainText
                                wrapMode: Text.WordWrap
                                font.pixelSize: theme.fontSmall
                            }
                            Text {
                                text: panelRoot._str(modelData.value_tr, "")
                                color: modelData.enabled ? theme.info : theme.muted
                                textFormat: Text.PlainText
                                font.pixelSize: theme.fontSmall
                                font.weight: Font.Medium
                            }
                        }
                    }
                }
            }

            // 6. Saklama ve Tek Tık Temizleme Politikaları
            Rectangle {
                Layout.fillWidth: true
                radius: theme.radius
                color: theme.surfaceAlt
                border.color: theme.border
                implicitHeight: retCol.implicitHeight + 24
                ColumnLayout {
                    id: retCol
                    anchors.fill: parent
                    anchors.margins: 12
                    spacing: 8
                    Text {
                        text: "5. Saklama ve Temizleme Politikaları"
                        color: theme.text
                        textFormat: Text.PlainText
                        font.pixelSize: 15
                        font.weight: Font.DemiBold
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "Kayıtlı sohbet: " + Number(panelRoot.retentionInfo.conversation_count || 0)
                            + " · Hafıza notu: " + Number(panelRoot.retentionInfo.memory_note_count || 0)
                            + " · Önbellek: " + panelRoot._str(panelRoot.retentionInfo.cache_display, "0 B")
                            + " · Karantina: " + panelRoot._str(panelRoot.retentionInfo.quarantine_display, "0 B")
                            + " · Yedekler: " + panelRoot._str(panelRoot.retentionInfo.rollback_display, "0 B")
                        color: theme.textSecondary
                        textFormat: Text.PlainText
                        wrapMode: Text.WordWrap
                        font.pixelSize: theme.fontSmall
                    }
                    Repeater {
                        model: panelRoot.cleanupActions
                        delegate: RowLayout {
                            required property var modelData
                            required property int index
                            Layout.fillWidth: true
                            spacing: 8
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 2
                                Text {
                                    Layout.fillWidth: true
                                    text: panelRoot._str(modelData.title_tr, "")
                                    color: theme.text
                                    textFormat: Text.PlainText
                                    font.pixelSize: theme.fontSmall
                                    font.weight: Font.Medium
                                    wrapMode: Text.WordWrap
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: panelRoot._str(modelData.detail_tr, "")
                                    color: theme.muted
                                    textFormat: Text.PlainText
                                    wrapMode: Text.WordWrap
                                    font.pixelSize: 12
                                }
                            }
                            ActionButton {
                                objectName: "cleanupBtn_" + panelRoot._str(modelData.id, String(index))
                                text: "Temizle"
                                compact: true
                                quiet: true
                                consent: true
                                enabled: Boolean(modelData.available)
                                onClicked: panelRoot.openCleanupDialog(modelData)
                            }
                        }
                    }
                }
            }
        }

        WipeCard {
            visible: panelRoot.activeTab === 0 && bridge !== null
            Layout.fillWidth: true
            bridge: panelRoot.host !== null && panelRoot.host.wipePlan !== undefined ? panelRoot.host
                : panelRoot.host !== null && panelRoot.host.privacyRollback !== undefined ? panelRoot.host.privacyRollback : null
        }

        // ============================================================
        // TAB 1: GÜVENLİ GERİ ALMA (ROLLBACK YÖNETİCİSİ)
        // ============================================================
        ColumnLayout {
            id: rollbackTabColumn
            objectName: "rollbackManagerSection"
            visible: panelRoot.activeTab === 1
            Layout.fillWidth: true
            spacing: 10

            Rectangle {
                Layout.fillWidth: true
                radius: theme.radiusControl
                color: theme.surfaceAlt
                border.color: theme.border
                implicitHeight: rbInfoText.implicitHeight + 18
                Text {
                    id: rbInfoText
                    anchors.fill: parent
                    anchors.margins: 9
                    text: "Yaver tarafından değiştirilen dosya ve yapılandırmalar SHA-256 doğrulamalı yedekle saklanır. "
                        + "Sonradan kullanıcı veya başka bir program tarafından değiştirilen dosyalar asla sessizce ezilmez; "
                        + "harici yayın/gönderim işlemleri 'Geri Alınamaz' olarak işaretlenir."
                    color: theme.textSecondary
                    textFormat: Text.PlainText
                    wrapMode: Text.WordWrap
                    font.pixelSize: theme.fontSmall
                    lineHeight: 1.35
                }
            }

            Rectangle {
                visible: panelRoot.effectiveRollbacks.length === 0
                Layout.fillWidth: true
                radius: theme.radius
                color: theme.surfaceAlt
                border.color: theme.borderSubtle
                implicitHeight: 76
                Text {
                    anchors.centerIn: parent
                    width: parent.width - 24
                    horizontalAlignment: Text.AlignHCenter
                    wrapMode: Text.WordWrap
                    textFormat: Text.PlainText
                    color: theme.muted
                    font.pixelSize: theme.fontBody
                    text: "Henüz kayıtlı bir geri alma veya harici işlem kaydı bulunmuyor."
                }
            }

            Repeater {
                model: panelRoot.effectiveRollbacks
                delegate: Rectangle {
                    required property var modelData
                    required property int index
                    objectName: "rollbackEntryCard_" + index
                    Layout.fillWidth: true
                    radius: theme.radius
                    color: theme.surfaceAlt
                    border.color: modelData.external_modification_detected
                        ? theme.warning
                        : (modelData.status === "backup_missing" ? theme.dangerBorder : theme.border)
                    implicitHeight: rbCardCol.implicitHeight + 22

                    ColumnLayout {
                        id: rbCardCol
                        anchors.fill: parent
                        anchors.margins: 11
                        spacing: 6

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 2
                                Text {
                                    Layout.fillWidth: true
                                    text: panelRoot._str(modelData.title_tr, "İşlem kaydı")
                                    color: theme.text
                                    textFormat: Text.PlainText
                                    font.pixelSize: theme.fontBody
                                    font.weight: Font.DemiBold
                                    wrapMode: Text.WordWrap
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: (panelRoot._str(modelData.path_masked, "").length > 0
                                        ? (panelRoot._str(modelData.path_masked, "") + " · ")
                                        : "")
                                        + panelRoot._str(modelData.category_label_tr, "")
                                        + (panelRoot._str(modelData.timestamp_utc, "").length > 0
                                            ? (" · " + panelRoot._str(modelData.timestamp_utc, ""))
                                            : "")
                                    color: theme.muted
                                    textFormat: Text.PlainText
                                    wrapMode: Text.WordWrap
                                    font.pixelSize: 12
                                }
                            }
                            StatusBadge {
                                text: modelData.reversible
                                    ? panelRoot._str(modelData.status_label_tr, "")
                                    : "Geri Alınamaz"
                                tone: panelRoot._rollbackTone(modelData)
                            }
                        }

                        // Irreversible / external modification / critical approval warning line
                        Rectangle {
                            visible: panelRoot._str(modelData.warning_tr, "").length > 0
                                || Boolean(modelData.external_modification_detected)
                                || Boolean(modelData.requires_explicit_approval)
                                || !Boolean(modelData.reversible)
                            Layout.fillWidth: true
                            radius: theme.radiusControl
                            color: modelData.external_modification_detected
                                ? theme.dangerBg
                                : theme.surface
                            border.color: modelData.external_modification_detected
                                ? theme.dangerBorder
                                : theme.borderSubtle
                            implicitHeight: rbWarnTxt.implicitHeight + 14
                            Text {
                                id: rbWarnTxt
                                anchors.fill: parent
                                anchors.margins: 7
                                wrapMode: Text.WordWrap
                                textFormat: Text.PlainText
                                font.pixelSize: 12
                                color: modelData.external_modification_detected
                                    ? theme.danger
                                    : (modelData.requires_explicit_approval ? theme.warning : theme.textSecondary)
                                text: !Boolean(modelData.reversible)
                                    ? ("Geri Alınamaz: " + panelRoot._str(modelData.reason_tr, panelRoot._str(modelData.warning_tr, "Harici işlem.")))
                                    : panelRoot._str(modelData.warning_tr, "")
                            }
                        }

                        // Action row
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            Text {
                                Layout.fillWidth: true
                                text: modelData.reversible
                                    ? ("Araç: " + panelRoot._str(modelData.tool, "sistem")
                                        + (modelData.requires_explicit_approval ? " · Açık onay / Polkit sınırı" : ""))
                                    : ("Araç: " + panelRoot._str(modelData.tool, "sistem") + " · Harici / geri alınamaz kayıt")
                                color: theme.subtle
                                textFormat: Text.PlainText
                                wrapMode: Text.WordWrap
                                font.pixelSize: 12
                            }
                            ActionButton {
                                objectName: "rollbackActionBtn_" + index
                                visible: Boolean(modelData.reversible)
                                text: modelData.status === "externally_modified"
                                    ? "Değişikliği İncele / Üstüne Yaz"
                                    : (modelData.status === "rolled_back" ? "Geri Alındı" : "Geri Al")
                                compact: true
                                consent: true
                                tone: modelData.status === "externally_modified"
                                    ? "danger"
                                    : (modelData.requires_explicit_approval ? "root" : "")
                                enabled: Boolean(modelData.can_rollback) || Boolean(modelData.can_force_overwrite)
                                onClicked: panelRoot.openRollbackDialog(modelData)
                            }
                        }
                    }
                }
            }
        }
    }
}

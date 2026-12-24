import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// İşlem Kayıtları — Muhafız tasarım standardında üst özet sayaçlar, kompakt filtreler,
// kısa işlem başlıkları, durum simgeleri ve açılabilir ayrıntılar. Ham loglar ana listede gizlidir.
ColumnLayout {
    id: logsRoot
    Theme { id: theme }
    objectName: "logsPage"
    spacing: 12

    // 0: İşlem Geçmişi, 1: Sistem Olayları
    property int activeTab: 0
    property string historyFilter: "all"
    property string searchText: ""
    property string typeFilter: "all"
    property int dateDays: 0
    property string systemFilter: "all"
    property string copyToastText: ""
    property string pendingDeleteOpId: ""
    property string pendingDeleteOpTitle: ""

    readonly property var operationMetrics: [
        { key: "all", kind: "", label: "Toplam görev", glyph: "logs" },
        { key: "pending", kind: "pending", label: "Onay bekliyor", glyph: "clock" },
        { key: "authorization", kind: "authorization", label: "Yetkilendirme bekliyor", glyph: "clock" },
        { key: "running", kind: "running", label: "Çalışıyor", glyph: "clock" },
        { key: "success", kind: "success", label: "Başarılı", glyph: "check" },
        { key: "failed", kind: "error", label: "Başarısız", glyph: "alert" },
        { key: "partial", kind: "partial", label: "Kısmi", glyph: "alert" },
        { key: "cancelled", kind: "cancelled", label: "İptal edilen", glyph: "close" },
        { key: "rejected", kind: "rejected", label: "Reddedilen", glyph: "close", optional: true },
        { key: "queued", kind: "queued", label: "Plan / seçim", glyph: "clock", optional: true },
        { key: "unknown", kind: "neutral", label: "Durumu bilinmiyor", glyph: "info", optional: true }
    ]
    readonly property var operationCounts: {
        var counts = ({})
        for (var i = 0; i < allOperations.length; ++i) {
            var kind = allOperations[i].displayStatusKind || "neutral"
            counts[kind] = (counts[kind] || 0) + 1
        }
        return counts
    }
    readonly property var typeOptions: [
        { key: "all", label: "Tüm türler" }, { key: "chat", label: "Sohbet görevi" },
        { key: "desktop", label: "Uygulama ve masaüstü" }, { key: "files", label: "Dosya" },
        { key: "packages", label: "Paket ve güncelleme" }, { key: "system", label: "Sistem bilgisi" },
        { key: "reminders", label: "Hatırlatıcı" }, { key: "other", label: "Diğer" }
    ]
    readonly property var dateOptions: [
        { days: 0, label: "Tüm zamanlar" }, { days: 1, label: "Bugün" },
        { days: 7, label: "Son 7 gün" }, { days: 30, label: "Son 30 gün" }
    ]

    function kindColor(k) {
        return k === "success" ? theme.success
            : (k === "partial" ? theme.warning
            : (k === "error" ? theme.danger
            : ((k === "pending" || k === "authorization" || k === "running" || k === "queued") ? theme.info : theme.muted)))
    }
    function kindIcon(k) {
        return k === "success" ? "check"
            : (k === "error" || k === "partial" ? "alert"
            : (k === "cancelled" || k === "rejected" ? "close" : "clock"))
    }

    Timer { id: copyToastTimer; interval: 4000; onTriggered: logsRoot.copyToastText = "" }
    function showCopyConfirmation(msg) {
        logsRoot.copyToastText = msg || "Kayıtlar panoya kopyalandı."
        copyToastTimer.restart()
    }

    readonly property var allOperations: backend.actions.operationHistory || []
    readonly property var filteredOperations: {
        var list = logsRoot.allOperations
        var metric = logsRoot.operationMetrics.find(function(m) { return m.key === logsRoot.historyFilter })
        var kind = metric ? metric.kind : ""
        var q = logsRoot.searchText.trim().toLocaleLowerCase()
        var out = []
        for (var i = 0; i < list.length; i++) {
            var r = list[i]
            if (kind && (r.displayStatusKind || "neutral") !== kind) continue
            if (logsRoot.typeFilter !== "all" && (r.displayTypeKey || "other") !== logsRoot.typeFilter) continue
            if (logsRoot.dateDays > 0 && (r.ageDays === undefined || r.ageDays >= logsRoot.dateDays)) continue
            if (q.length > 0) {
                var taskText = [r.displayTitle, r.displayNote, r.displayType].join(" ").toLocaleLowerCase()
                var stepMatch = (r.displaySteps || []).some(function(step) {
                    return [step.title, step.note].join(" ").toLocaleLowerCase().indexOf(q) >= 0
                })
                if (taskText.indexOf(q) < 0 && !stepMatch) continue
            }
            out.push(r)
        }
        return out
    }

    readonly property var allSystemEvents: (logsRoot.visible && !technicalToggle.checked && logsRoot.activeTab === 1)
        ? (backend.systemEvents || []) : []
    readonly property var systemSummary: (logsRoot.visible && !technicalToggle.checked && logsRoot.activeTab === 1)
        ? (backend.systemEventsSummary || {}) : ({})
    readonly property var filteredSystemEvents: {
        var list = logsRoot.allSystemEvents
        if (logsRoot.systemFilter === "all") return list
        var out = []
        for (var i = 0; i < list.length; i++)
            if ((list[i].severityKey || "info") === logsRoot.systemFilter) out.push(list[i])
        return out
    }

    // ---- TOP BAR: TABS + COPY ALL + TECHNICAL TOGGLE ----
    RowLayout {
        Layout.fillWidth: true
        spacing: 8

        Flow {
            Layout.fillWidth: true
            spacing: 8
            visible: !technicalToggle.checked
            TabAction {
                objectName: "operationsHistoryTab"
                text: logsRoot.allOperations.length > 0 ? "İşlem Geçmişi (" + logsRoot.allOperations.length + ")" : "İşlem Geçmişi"
                selected: logsRoot.activeTab === 0
                quiet: logsRoot.activeTab !== 0
                onClicked: logsRoot.activeTab = 0
            }
            TabAction {
                objectName: "systemEventsTab"
                text: "Sistem Olayları"
                selected: logsRoot.activeTab === 1
                quiet: logsRoot.activeTab !== 1
                onClicked: {
                    logsRoot.activeTab = 1
                    backend.refreshSystemEvents()
                }
            }
        }

        Text {
            visible: technicalToggle.checked
            Layout.fillWidth: true
            text: "Teknik tanılama kayıtları"
            color: theme.text; font.pixelSize: 18; font.weight: Font.DemiBold
        }

        RowLayout {
            objectName: "logHeaderActionsRow"
            spacing: 8
            UiCheck {
                id: technicalToggle
                objectName: "technicalLogsToggle"
                Layout.fillWidth: false
                text: "Teknik ayrıntılar"
                checked: false
            }
            ActionButton {
                objectName: "copyAllOperationsButton"
                visible: logsRoot.activeTab === 0
                compact: true; quiet: true
                glyph: "copy"
                text: "Tümünü kopyala"
                hint: "Tüm işlem geçmişini ve ayrıntıları panoya kopyalar."
                onClicked: logsRoot.showCopyConfirmation(backend.copyAllOperationHistory("all"))
            }
            ActionButton {
                objectName: "clearAllOperationsButton"
                visible: !technicalToggle.checked && logsRoot.activeTab === 0
                enabled: logsRoot.allOperations.length > 0
                compact: true; quiet: true
                glyph: "trash"
                text: "Tümünü sil"
                hint: "Tamamlanmış tüm işlem kayıtlarını kalıcı olarak siler."
                onClicked: clearAllOperationsDialog.open()
            }
            ActionButton {
                objectName: "copyAllSystemEventsButton"
                visible: logsRoot.activeTab === 1
                compact: true; quiet: true
                glyph: "copy"
                text: "Tümünü kopyala"
                hint: "Tüm sistem olaylarını ve ham journalctl kayıtlarını panoya kopyalar."
                onClicked: logsRoot.showCopyConfirmation(backend.copyAllSystemEvents("all"))
            }
            ActionButton {
                objectName: "clearAllSystemEventsButton"
                visible: !technicalToggle.checked && logsRoot.activeTab === 1
                enabled: logsRoot.filteredSystemEvents.length > 0
                compact: true; quiet: true
                glyph: "trash"
                text: "Tümünü kaldır"
                hint: "Listelenen olayları Yaver görünümünden kaldırır; Linux sistem günlüğü silinmez."
                onClicked: clearAllSystemEventsDialog.open()
            }
            ActionButton {
                objectName: "restoreSystemEventsButton"
                visible: !technicalToggle.checked && logsRoot.activeTab === 1
                    && ((backend.systemEventsSummary || {}).hiddenCount || 0) > 0
                compact: true; quiet: true
                glyph: "refresh"
                text: "Kaldırılanları göster (" + ((backend.systemEventsSummary || {}).hiddenCount || 0) + ")"
                hint: "Kaldırdığın olayları yeniden listeler."
                onClicked: backend.restoreDismissedSystemEvents()
            }
            ActionButton {
                objectName: "refreshSystemEventsButton"
                visible: !technicalToggle.checked && logsRoot.activeTab === 1
                compact: true; quiet: true
                glyph: "refresh"
                text: "Yenile"
                onClicked: backend.refreshSystemEvents()
            }
        }
    }

    StatusBadge {
        objectName: "logCopyToast"
        Layout.fillWidth: true
        visible: logsRoot.copyToastText.length > 0
        tone: "success"
        text: logsRoot.copyToastText
    }

    // ---- SUMMARY KPI COUNTERS (Tab 0: İşlem Geçmişi) ----
    GridLayout {
        objectName: "operationSummaryRow"
        Layout.fillWidth: true
        visible: !technicalToggle.checked && logsRoot.activeTab === 0
        columns: logsRoot.width >= 840 ? 4 : (logsRoot.width >= 580 ? 3 : 2)
        columnSpacing: 10
        rowSpacing: 8

        Repeater {
            model: logsRoot.operationMetrics
            delegate: MetricSummaryTile {
                required property var modelData
                readonly property string filterKey: modelData.key
                readonly property int count: filterKey === "all" ? logsRoot.allOperations.length
                    : (logsRoot.operationCounts[modelData.kind] || 0)

                objectName: "operationMetric_" + filterKey
                visible: !modelData.optional || count > 0 || active
                label: modelData.label
                value: String(count)
                glyph: modelData.glyph
                toneColor: filterKey === "all" ? theme.accent : logsRoot.kindColor(modelData.kind)
                active: logsRoot.historyFilter === filterKey
                onClicked: logsRoot.historyFilter = active ? "all" : filterKey
            }
        }
    }

    // ---- SUMMARY KPI COUNTERS (Tab 1: Sistem Olayları) ----
    GridLayout {
        objectName: "systemSummaryRow"
        Layout.fillWidth: true
        visible: logsRoot.visible && !technicalToggle.checked && logsRoot.activeTab === 1
        columns: logsRoot.width >= 740 ? 4 : 2
        columnSpacing: 12
        rowSpacing: 10

        MetricSummaryTile {
            label: "Toplam Olay"
            value: String(logsRoot.systemSummary.totalCount || 0)
            glyph: "logs"
            toneColor: theme.accent
            active: logsRoot.systemFilter === "all"
            onClicked: logsRoot.systemFilter = "all"
        }
        MetricSummaryTile {
            label: "Kritik"
            value: String(logsRoot.systemSummary.criticalCount || 0)
            glyph: "alert"
            toneColor: theme.danger
            active: logsRoot.systemFilter === "critical"
            onClicked: logsRoot.systemFilter = (logsRoot.systemFilter === "critical" ? "all" : "critical")
        }
        MetricSummaryTile {
            label: "Uyarı"
            value: String(logsRoot.systemSummary.warningCount || 0)
            glyph: "alert"
            toneColor: theme.warning
            active: logsRoot.systemFilter === "warning"
            onClicked: logsRoot.systemFilter = (logsRoot.systemFilter === "warning" ? "all" : "warning")
        }
        MetricSummaryTile {
            label: "Bilgilendirme"
            value: String(logsRoot.systemSummary.infoCount || 0)
            glyph: "info"
            toneColor: theme.success
            active: logsRoot.systemFilter === "info"
            onClicked: logsRoot.systemFilter = (logsRoot.systemFilter === "info" ? "all" : "info")
        }
    }

    ActionButton {
        objectName: "copyFilteredOperationsButton"
        visible: !technicalToggle.checked && logsRoot.activeTab === 0 && logsRoot.historyFilter !== "all"
        compact: true; quiet: true; implicitHeight: 28
        text: "Filtreleneni kopyala"
        onClicked: logsRoot.showCopyConfirmation(backend.copyAllOperationHistory(logsRoot.historyFilter))
    }

    RowLayout {
        objectName: "operationHistorySearchRow"
        Layout.fillWidth: true
        spacing: 8
        visible: !technicalToggle.checked && logsRoot.activeTab === 0
        UiSearchField {
            objectName: "operationHistorySearch"
            Layout.fillWidth: true
            placeholderText: "İşlemlerde ara…"
            onTextChanged: logsRoot.searchText = text
        }
        UiCombo { label: "İşlem türü"
            objectName: "operationTypeFilter"
            implicitWidth: Math.min(190, logsRoot.width * 0.25)
            model: logsRoot.typeOptions.map(function(o) { return o.label })
            onActivated: function(i) { logsRoot.typeFilter = logsRoot.typeOptions[i].key }
        }
        UiCombo { label: "Tarih aralığı"
            objectName: "operationDateFilter"
            implicitWidth: Math.min(140, logsRoot.width * 0.2)
            model: logsRoot.dateOptions.map(function(o) { return o.label })
            onActivated: function(i) { logsRoot.dateDays = logsRoot.dateOptions[i].days }
        }
    }

    Text {
        objectName: "operationRetentionHint"
        Layout.fillWidth: true
        visible: !technicalToggle.checked && logsRoot.activeTab === 0
        text: "En fazla " + (backend.actions.maxHistoryRecords || 200) + " işlem kaydı saklanır; yeni kayıt eklendikçe en eski kayıt otomatik temizlenir."
        textFormat: Text.PlainText
        color: theme.muted
        font.pixelSize: 12
        wrapMode: Text.WordWrap
    }

    // Compact System Status Card (Tab 1)
    SurfaceCard {
        id: systemSummaryCard
        objectName: "systemEventsSummaryCard"
        Layout.fillWidth: true
        visible: logsRoot.visible && !technicalToggle.checked && logsRoot.activeTab === 1
        implicitHeight: summaryCol.implicitHeight + 24
        radius: theme.radiusCard
        border.color: (logsRoot.systemSummary.tone || "") === "error" ? theme.dangerBorder : theme.border
        ColumnLayout {
            id: summaryCol
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
            spacing: 4
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                LineIcon {
                    width: 16; height: 16
                    kind: (logsRoot.systemSummary.tone || "") === "error" || (logsRoot.systemSummary.tone || "") === "warning" ? "alert" : "check"
                    ink: (logsRoot.systemSummary.tone || "") === "error" ? theme.danger
                        : ((logsRoot.systemSummary.tone || "") === "warning" ? theme.warning : theme.success)
                }
                Text {
                    objectName: "systemEventsStatusTitle"
                    Layout.fillWidth: true
                    text: logsRoot.systemSummary.status || "Sistem kararlı görünüyor"
                    textFormat: Text.PlainText; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                }
            }
            Text {
                objectName: "systemEventsSummaryText"
                Layout.fillWidth: true
                text: logsRoot.systemSummary.summary || ""
                textFormat: Text.PlainText; color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap
            }
        }
    }

    Flow {
        objectName: "systemEventsFilters"
        Layout.fillWidth: true; spacing: 6
        visible: !technicalToggle.checked && logsRoot.activeTab === 1
        TabAction { chip: true; objectName: "sysFilterAll"; text: "Tümü (" + (logsRoot.systemSummary.totalCount || 0) + ")"; selected: logsRoot.systemFilter === "all"; quiet: !selected; implicitHeight: 28; onClicked: logsRoot.systemFilter = "all" }
        TabAction { chip: true; objectName: "sysFilterCritical"; text: ((logsRoot.systemSummary.criticalCount || 0) > 0 ? "Kritik (" + (logsRoot.systemSummary.criticalCount || 0) + ")" : "Kritik"); selected: logsRoot.systemFilter === "critical"; quiet: !selected; implicitHeight: 28; onClicked: logsRoot.systemFilter = "critical" }
        TabAction { chip: true; objectName: "sysFilterWarning"; text: ((logsRoot.systemSummary.warningCount || 0) > 0 ? "Uyarı (" + (logsRoot.systemSummary.warningCount || 0) + ")" : "Uyarı"); selected: logsRoot.systemFilter === "warning"; quiet: !selected; implicitHeight: 28; onClicked: logsRoot.systemFilter = "warning" }
        TabAction { chip: true; objectName: "sysFilterInfo"; text: ((logsRoot.systemSummary.infoCount || 0) > 0 ? "Bilgilendirme (" + (logsRoot.systemSummary.infoCount || 0) + ")" : "Bilgilendirme"); selected: logsRoot.systemFilter === "info"; quiet: !selected; implicitHeight: 28; onClicked: logsRoot.systemFilter = "info" }
        ActionButton {
            objectName: "copyFilteredSystemEventsButton"
            visible: logsRoot.systemFilter !== "all"
            compact: true; quiet: true; implicitHeight: 28
            text: "Filtreleneni kopyala"
            onClicked: logsRoot.showCopyConfirmation(backend.copyAllSystemEvents(logsRoot.systemFilter))
        }
    }

    // Technical view controls (only when Teknik ayrıntılar is enabled)
    ColumnLayout {
        Layout.fillWidth: true; spacing: 8
        visible: technicalToggle.checked
        Flow {
            Layout.fillWidth: true; spacing: 8
            ActionButton { objectName: "copyLogsButton"; text: "Kayıtları kopyala"; glyph: "copy"; compact: true; onClicked: backend.copyEvents() }
            ActionButton { objectName: "clearTechnicalLogsButton"; text: "Teknik kayıtları temizle"; glyph: "trash"; compact: true; quiet: true; onClicked: clearTechnicalEventsDialog.open() }
        }
        DiagnosticActions {}
        DetailsSection {
            objectName: "telemetryHistoryDetails"
            Layout.fillWidth: true
            visible: (backend.actions.telemetryHistory || []).length > 0
            title: "Salt okunur sistem sorguları (" + (backend.actions.telemetryHistory || []).length + ")"
            Repeater {
                model: (backend.actions.telemetryHistory || []).slice(0, 20)
                delegate: Text {
                    required property var modelData
                    Layout.fillWidth: true; textFormat: Text.PlainText; wrapMode: Text.Wrap
                    color: theme.muted; font.pixelSize: 12
                    text: (modelData.displayTime || "") + " · " + (modelData.displayTitle || modelData.title || "") + " (" + (modelData.displayState || "") + ")"
                }
            }
        }
    }

    // ---- TAB 0: CLEAN OPERATION CARDS (Short titles, status icons, expandable details; NO raw logs inline!) ----
    EmptyState {
        Layout.fillWidth: true
        objectName: "operationHistoryEmpty"
        visible: logsRoot.visible && !technicalToggle.checked && logsRoot.activeTab === 0 && logsRoot.filteredOperations.length === 0
        glyph: "logs"
        text: logsRoot.allOperations.length === 0
            ? "Henüz kaydedilmiş bir bilgisayar işlemi yok."
            : "Bu filtreye uyan işlem kaydı bulunmuyor."
    }
    Item { Layout.fillHeight: true; visible: logsRoot.visible && !technicalToggle.checked && logsRoot.activeTab === 0 && logsRoot.filteredOperations.length === 0 }  // keeps the rows above together

    ListView {
        id: operationsList
        objectName: "operationHistoryList"
        visible: !technicalToggle.checked && logsRoot.activeTab === 0 && logsRoot.filteredOperations.length > 0
        Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 8
        model: logsRoot.visible && !technicalToggle.checked && logsRoot.activeTab === 0 ? logsRoot.filteredOperations : []
        ScrollBar.vertical: UiScrollBar {}
        delegate: Column {
            id: opItem
            required property var modelData
            required property int index
            property bool detailsOpen: false
            property bool stepsOpen: false
            readonly property bool newDay: index === 0
                || (logsRoot.filteredOperations[index - 1] || {}).dateLabel !== modelData.dateLabel
            readonly property color kColor: logsRoot.kindColor(modelData.displayStatusKind)
            width: Math.max(0, operationsList.width - 10)
            spacing: 6

            Text {
                objectName: "operationDateHeader"
                visible: opItem.newDay
                topPadding: opItem.index === 0 ? 0 : 8
                text: opItem.modelData.dateLabel || ""
                color: theme.muted; font.pixelSize: 12; font.weight: Font.DemiBold; font.letterSpacing: 0.6
            }

            SurfaceCard {
                objectName: "taskHistoryCard"
                width: parent.width
                height: entry.implicitHeight + 24
                radius: 14
                border.color: opItem.modelData.displayStatusKind === "error" ? theme.dangerBorder : theme.border

                ColumnLayout {
                    id: entry
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                    spacing: 6

                    RowLayout {
                        Layout.fillWidth: true; spacing: 10
                        Rectangle {
                            width: 30; height: 30; radius: 9
                            color: Qt.rgba(opItem.kColor.r, opItem.kColor.g, opItem.kColor.b, 0.14)
                            border.color: Qt.rgba(opItem.kColor.r, opItem.kColor.g, opItem.kColor.b, 0.34)
                            LineIcon {
                                anchors.centerIn: parent
                                width: 15; height: 15
                                kind: logsRoot.kindIcon(opItem.modelData.displayStatusKind)
                                ink: opItem.kColor
                            }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 1
                            Text {
                                Layout.fillWidth: true
                                text: opItem.modelData.displayTitle || opItem.modelData.title || ""
                                color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                                maximumLineCount: 1; elide: Text.ElideRight; textFormat: Text.PlainText
                            }
                            Text {
                                Layout.fillWidth: true
                                text: (opItem.modelData.displayType || "İşlem")
                                    + (opItem.modelData.displayClock ? " · " + opItem.modelData.displayClock : "")
                                    + (opItem.modelData.displayDuration ? " · " + opItem.modelData.displayDuration : "")
                                color: theme.muted; font.pixelSize: 12; elide: Text.ElideRight; textFormat: Text.PlainText
                            }
                        }
                        Rectangle {
                            radius: 8; implicitHeight: 22; implicitWidth: opStLbl.implicitWidth + 12
                            color: Qt.rgba(opItem.kColor.r, opItem.kColor.g, opItem.kColor.b, 0.14)
                            border.color: Qt.rgba(opItem.kColor.r, opItem.kColor.g, opItem.kColor.b, 0.34)
                            Text {
                                id: opStLbl
                                objectName: "operationStatusLabel"
                                anchors.centerIn: parent
                                text: opItem.modelData.displayState || opItem.modelData.state || ""
                                color: opItem.kColor; font.pixelSize: 12; font.weight: Font.DemiBold
                            }
                        }
                        ActionButton {
                            objectName: "operationResultDetails"
                            visible: (opItem.modelData.displayNote || "").length > 0
                                || (opItem.modelData.technicalText || "").length > 0
                                || (opItem.modelData.displaySteps || []).length > 0
                            compact: true; quiet: true; implicitHeight: 26
                            text: opItem.detailsOpen ? "Gizle" : "Ayrıntılar"
                            onClicked: opItem.detailsOpen = !opItem.detailsOpen
                        }
                        ActionButton {
                            objectName: "deleteOperationButton"
                            visible: (opItem.modelData.id || "").length > 0
                            enabled: opItem.modelData.canDeleteOperation === true
                            compact: true; quiet: true; implicitHeight: 26
                            glyph: "trash"
                            text: "Sil"
                            hint: "Bu işlem kaydını kalıcı olarak siler."
                            onClicked: {
                                logsRoot.pendingDeleteOpId = opItem.modelData.id || ""
                                logsRoot.pendingDeleteOpTitle = opItem.modelData.displayTitle || opItem.modelData.title || "İşlem kaydı"
                                deleteOneOperationDialog.open()
                            }
                        }
                    }

                    Text {
                        Layout.fillWidth: true
                        visible: opItem.modelData.isLive === true && !opItem.detailsOpen
                        text: (opItem.modelData.liveToolCalls ? opItem.modelData.liveToolCalls + " adım · " : "")
                            + (opItem.modelData.displayNote || "")
                            + (opItem.modelData.liveQuota ? " · Kota " + opItem.modelData.liveQuota : "")
                        color: theme.muted
                        font.pixelSize: 12
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        maximumLineCount: 2
                        elide: Text.ElideRight
                    }
                    // Expandable detail drawer (note + technical details strictly hidden until expanded)
                    Rectangle {
                        visible: opItem.detailsOpen
                        Layout.fillWidth: true
                        implicitHeight: opDetCol.implicitHeight + 18
                        radius: 10
                        color: theme.background
                        border.color: theme.borderSubtle
                        ColumnLayout {
                            id: opDetCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                            spacing: 6
                            Text {
                                visible: (opItem.modelData.displayNote || "").length > 0
                                Layout.fillWidth: true
                                text: opItem.modelData.displayNote || ""
                                color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }
                            ActionButton {
                                objectName: "operationStepsToggle"
                                visible: (opItem.modelData.displaySteps || []).length > 0
                                compact: true; quiet: true
                                text: opItem.stepsOpen ? "Alt adımları gizle"
                                    : "Alt adımları göster (" + (opItem.modelData.displaySteps || []).length + ")"
                                onClicked: opItem.stepsOpen = !opItem.stepsOpen
                            }
                            Repeater {
                                model: opItem.detailsOpen && opItem.stepsOpen ? (opItem.modelData.displaySteps || []) : []
                                delegate: ColumnLayout {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    spacing: 2
                                    Text {
                                        Layout.fillWidth: true
                                        text: modelData.title + " · " + modelData.state
                                            + (modelData.duration ? " · " + modelData.duration : "")
                                        color: theme.textSecondary
                                        font.pixelSize: 12
                                        wrapMode: Text.Wrap
                                        textFormat: Text.PlainText
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        visible: (modelData.note || "").length > 0
                                        text: modelData.note || ""
                                        color: theme.muted
                                        font.pixelSize: 12
                                        wrapMode: Text.Wrap
                                        textFormat: Text.PlainText
                                    }
                                }
                            }
                            TextEdit {
                                id: details
                                visible: text.length > 0
                                Layout.fillWidth: true
                                Layout.maximumWidth: Math.max(0, entry.width - 20)
                                text: opItem.detailsOpen ? (opItem.modelData.technicalMetaText || "") : ""
                                readOnly: true; selectByMouse: true; textFormat: TextEdit.PlainText
                                color: theme.muted; font.pixelSize: 12; font.family: "monospace"
                                wrapMode: TextEdit.WrapAtWordBoundaryOrAnywhere
                            }
                        }
                    }
                }
            }
        }
    }

    // ---- TAB 1: SYSTEM EVENTS LIST ----
    EmptyState {
        Layout.fillWidth: true
        objectName: "systemEventsEmpty"
        visible: logsRoot.visible && !technicalToggle.checked && logsRoot.activeTab === 1 && logsRoot.filteredSystemEvents.length === 0
        glyph: "check"
        text: logsRoot.systemFilter === "all"
            ? ((logsRoot.systemSummary.hiddenCount || 0) > 0
                ? "Görünür olay yok. Kaldırılan olaylar sistem günlüğünde duruyor; yeni olaylar burada görünecek."
                : "Bu açılışta kaydedilmiş sistem, çekirdek veya servis olayı bulunmuyor.")
            : "Bu filtreye uyan sistem olayı bulunmuyor."
    }
    Item { Layout.fillHeight: true; visible: logsRoot.visible && !technicalToggle.checked && logsRoot.activeTab === 1 && logsRoot.filteredSystemEvents.length === 0 }  // keeps the rows above together

    ListView {
        id: systemList
        objectName: "simpleEventsList"
        visible: !technicalToggle.checked && logsRoot.activeTab === 1 && logsRoot.filteredSystemEvents.length > 0
        Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 8
        model: logsRoot.visible && !technicalToggle.checked && logsRoot.activeTab === 1 ? logsRoot.filteredSystemEvents : []
        ScrollBar.vertical: UiScrollBar {}
        delegate: SurfaceCard {
            id: eventCard
            required property var modelData
            required property int index
            property bool rawExpanded: false
            readonly property color evTone: modelData.severityKey === "critical" ? theme.danger
                : (modelData.severityKey === "warning" ? theme.warning : theme.info)
            objectName: "simpleLogRow"
            width: Math.max(0, systemList.width - 10)
            height: sysCol.implicitHeight + 24
            radius: 14
            border.color: modelData.severityKey === "critical" ? theme.dangerBorder : theme.border

            ColumnLayout {
                id: sysCol
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                spacing: 6

                RowLayout {
                    Layout.fillWidth: true; spacing: 10
                    Rectangle {
                        width: 30; height: 30; radius: 9
                        color: Qt.rgba(eventCard.evTone.r, eventCard.evTone.g, eventCard.evTone.b, 0.14)
                        border.color: Qt.rgba(eventCard.evTone.r, eventCard.evTone.g, eventCard.evTone.b, 0.34)
                        LineIcon {
                            anchors.centerIn: parent; width: 15; height: 15
                            kind: modelData.severityKey === "info" ? "info" : "alert"
                            ink: eventCard.evTone
                        }
                    }
                    ColumnLayout {
                        Layout.fillWidth: true; spacing: 1
                        Text {
                            objectName: "systemEventTitle"
                            Layout.fillWidth: true
                            text: modelData.title || modelData.summary || ""
                            textFormat: Text.PlainText; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                            maximumLineCount: 2; elide: Text.ElideRight; wrapMode: Text.WordWrap
                        }
                        Text {
                            Layout.fillWidth: true
                            text: (modelData.category || "Sistem")
                                + " · " + (modelData.lastSeen || modelData.fullTime || modelData.time || "")
                                + ((modelData.count || 1) > 1 ? " · " + modelData.count + " kez" : "")
                                + ((modelData.newSinceDismiss || 0) > 0 ? " · kaldırıldıktan sonra " + modelData.newSinceDismiss + " yeni kayıt" : "")
                            textFormat: Text.PlainText; color: theme.muted; font.pixelSize: 12; elide: Text.ElideRight
                        }
                    }
                    Rectangle {
                        objectName: "systemEventStateBadge"
                        visible: (modelData.stateLabel || "").length > 0 && (modelData.state || "active") !== "active"
                        radius: 8; implicitWidth: stateText.implicitWidth + 12; implicitHeight: 22
                        color: "transparent"
                        border.color: theme.border
                        Text {
                            id: stateText; anchors.centerIn: parent
                            text: modelData.stateLabel || ""
                            textFormat: Text.PlainText; color: theme.muted; font.pixelSize: 12; font.weight: Font.DemiBold
                        }
                    }
                    Rectangle {
                        radius: 8; implicitWidth: sevText.implicitWidth + 12; implicitHeight: 22
                        color: Qt.rgba(eventCard.evTone.r, eventCard.evTone.g, eventCard.evTone.b, 0.14)
                        border.color: Qt.rgba(eventCard.evTone.r, eventCard.evTone.g, eventCard.evTone.b, 0.36)
                        Text {
                            id: sevText; anchors.centerIn: parent
                            text: modelData.severity || modelData.level || "Bilgi"
                            textFormat: Text.PlainText; color: eventCard.evTone; font.pixelSize: 12; font.weight: Font.DemiBold
                        }
                    }
                }

                Text {
                    objectName: "systemEventDescription"
                    visible: (modelData.description || "").length > 0
                    Layout.fillWidth: true; Layout.leftMargin: 40
                    text: modelData.description || ""
                    textFormat: Text.PlainText; color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap
                }

                Text {
                    objectName: "systemEventStateNote"
                    visible: (modelData.stateNote || "").length > 0
                    Layout.fillWidth: true; Layout.leftMargin: 40
                    text: "Güncel durum: " + (modelData.stateNote || "")
                    textFormat: Text.PlainText; color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                }

                Text {
                    objectName: "systemEventAction"
                    visible: (modelData.action || "").length > 0
                    Layout.fillWidth: true; Layout.leftMargin: 40
                    text: "Öneri: " + (modelData.action || "")
                    textFormat: Text.PlainText; color: modelData.needsAction ? eventCard.evTone : theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                }

                Flow {
                    Layout.fillWidth: true; Layout.leftMargin: 40; spacing: 8
                    ActionButton {
                        objectName: "systemEventRawToggle"
                        compact: true; quiet: true; implicitHeight: 26
                        visible: (modelData.rawLog || "").length > 0
                        text: eventCard.rawExpanded ? "Teknik ayrıntıları gizle" : "Teknik ayrıntılar"
                        onClicked: eventCard.rawExpanded = !eventCard.rawExpanded
                    }
                    ActionButton {
                        objectName: "inspectSystemEventButton"
                        compact: true; quiet: true; implicitHeight: 26
                        glyph: "search"
                        enabled: !backend.busy && !backend.network.busy
                        text: "Yaver ile incele"
                        hint: "Önce bilgisayardaki gerçek durumu okuyarak yerel kök neden analizi yapar; yetmezse modele kanıtla birlikte sorar."
                        onClicked: backend.inspectSystemEvent(modelData)
                    }
                    ActionButton {
                        objectName: "dismissSystemEventButton"
                        compact: true; quiet: true; implicitHeight: 26
                        glyph: "trash"
                        text: "Kaldır"
                        hint: "Bu olayı Yaver görünümünden kaldırır. Aynı olay yeniden olursa tekrar görünür; sistem günlüğü silinmez."
                        onClicked: {
                            // Dismissal rebuilds the model and destroys this delegate synchronously: keep the
                            // page reference before the call.
                            var page = logsRoot
                            var key = modelData.groupKey || ""
                            if (backend.dismissSystemEvent(key))
                                page.showCopyConfirmation("Olay görünümden kaldırıldı. Sistem günlüğü değişmedi.")
                        }
                    }
                }

                Rectangle {
                    visible: eventCard.rawExpanded && (modelData.rawLog || "").length > 0
                    Layout.fillWidth: true; Layout.leftMargin: 40
                    implicitHeight: rawBoxCol.implicitHeight + 16
                    radius: 10; color: theme.background; border.color: theme.borderSubtle
                    ColumnLayout {
                        id: rawBoxCol
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                        spacing: 6
                        RowLayout {
                            Layout.fillWidth: true
                            Text { Layout.fillWidth: true; text: "Ham journalctl kaydı (" + (modelData.source || "sistem") + ")"; color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText }
                            ActionButton { compact: true; quiet: true; implicitHeight: 24; text: "Kopyala"; onClicked: backend.copyText(modelData.rawFullLog || modelData.rawLog || "") }
                        }
                        TextEdit {
                            objectName: "systemEventRawLog"
                            Layout.fillWidth: true
                            text: modelData.rawLog || ""
                            readOnly: true; selectByMouse: true; textFormat: TextEdit.PlainText
                            color: theme.textSecondary; font.pixelSize: 12; font.family: "monospace"; wrapMode: TextEdit.WrapAnywhere
                        }
                    }
                }
            }
        }
    }

    // ---- TECHNICAL LOGS VIEW (Only when explicitly toggled ON) ----
    ListView {
        id: technicalList
        objectName: "technicalEventsList"
        visible: technicalToggle.checked
        Layout.fillWidth: true; Layout.fillHeight: true; clip: true; spacing: 6
        model: logsRoot.visible && technicalToggle.checked ? backend.technicalEvents : []
        ScrollBar.vertical: UiScrollBar {}
        delegate: SurfaceCard {
            required property var modelData
            objectName: "technicalLogRow"
            width: Math.max(0, technicalList.width - 10)
            height: body.implicitHeight + 18
            radius: 12
            ColumnLayout {
                id: body
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                spacing: 4
                readonly property string repeats: modelData.count > 1 ? " · " + modelData.count + " kez, ilk " + modelData.firstTime : ""
                RowLayout {
                    Text {
                        text: modelData.fullTime + " · " + modelData.level + (modelData.kind ? " · " + modelData.kind : "") + body.repeats
                        color: modelData.level === "Hata" ? theme.danger : theme.textSecondary
                        font.pixelSize: 12; textFormat: Text.PlainText; Layout.fillWidth: true; wrapMode: Text.WordWrap
                    }
                    ActionButton { text: "Kopyala"; compact: true; implicitHeight: 26; quiet: true; onClicked: backend.copyText(modelData.fullTime + " · " + modelData.level + body.repeats + " · " + modelData.detail) }
                }
                Text {
                    text: modelData.detail
                    textFormat: Text.PlainText; color: theme.muted; font.pixelSize: 12; font.family: "monospace"
                    wrapMode: Text.WrapAnywhere; Layout.fillWidth: true
                }
            }
        }
    }

    UiDialog {
        id: deleteOneOperationDialog
        objectName: "deleteOneOperationDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        title: "İşlem kaydı silinsin mi?"
        tone: "error"
        footer: UiDialogActions {
            ActionButton { text: "Vazgeç"; quiet: true; onClicked: deleteOneOperationDialog.reject() }
            ActionButton {
                objectName: "confirmDeleteOneOperation"
                text: "Sil"
                tone: "danger"
                primary: true
                onClicked: deleteOneOperationDialog.accept()
            }
        }
        onAccepted: {
            if (logsRoot.pendingDeleteOpId && backend.actions.deleteOperation(logsRoot.pendingDeleteOpId)) {
                logsRoot.showCopyConfirmation("İşlem kaydı silindi.")
            }
            logsRoot.pendingDeleteOpId = ""
            logsRoot.pendingDeleteOpTitle = ""
        }
        Text {
            width: parent.width
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            color: theme.textSecondary
            text: "'" + logsRoot.pendingDeleteOpTitle + "' işlem kaydı kalıcı olarak silinecek. Bu işlem geri alınamaz."
        }
    }

    UiDialog {
        id: clearAllOperationsDialog
        objectName: "clearAllOperationsDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        title: "Tüm işlem kayıtları silinsin mi?"
        tone: "error"
        footer: UiDialogActions {
            ActionButton { text: "Vazgeç"; quiet: true; onClicked: clearAllOperationsDialog.reject() }
            ActionButton {
                objectName: "confirmClearAllOperations"
                text: "Tümünü sil"
                tone: "danger"
                primary: true
                onClicked: clearAllOperationsDialog.accept()
            }
        }
        onAccepted: {
            var removed = backend.actions.clearOperationHistory()
            logsRoot.showCopyConfirmation(removed > 0 ? (removed + " işlem kaydı silindi.") : "Silinecek tamamlanmış işlem kaydı yok.")
        }
        Text {
            width: parent.width
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            color: theme.textSecondary
            text: logsRoot.allOperations.length + " işlem kaydı kalıcı olarak silinecek. Devam eden işlemler korunur; bu işlem geri alınamaz."
        }
    }

    UiDialog {
        id: clearAllSystemEventsDialog
        objectName: "clearAllSystemEventsDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        title: "Listelenen olaylar kaldırılsın mı?"
        footer: UiDialogActions {
            ActionButton { text: "Vazgeç"; quiet: true; onClicked: clearAllSystemEventsDialog.reject() }
            ActionButton {
                objectName: "confirmClearAllSystemEvents"
                text: "Kaldır"
                primary: true
                onClicked: clearAllSystemEventsDialog.accept()
            }
        }
        onAccepted: {
            var n = backend.dismissAllSystemEvents(logsRoot.systemFilter)
            logsRoot.showCopyConfirmation(n + " olay görünümden kaldırıldı. Yeni olaylar görünmeye devam eder.")
        }
        Text {
            width: parent.width
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            color: theme.textSecondary
            text: logsRoot.filteredSystemEvents.length + " olay Yaver görünümünden kaldırılacak. Linux sistem günlüğü (journalctl) silinmez. Aynı olay yeniden olursa veya yeni bir olay oluşursa listede görünür. \"Kaldırılanları göster\" ile geri getirebilirsin."
        }
    }

    UiDialog {
        id: clearTechnicalEventsDialog
        objectName: "clearTechnicalEventsDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        title: "Teknik kayıtlar temizlensin mi?"
        tone: "error"
        footer: UiDialogActions {
            ActionButton { text: "Vazgeç"; quiet: true; onClicked: clearTechnicalEventsDialog.reject() }
            ActionButton {
                objectName: "confirmClearTechnicalEvents"
                text: "Temizle"
                tone: "danger"
                primary: true
                onClicked: clearTechnicalEventsDialog.accept()
            }
        }
        onAccepted: {
            backend.clearEvents()
            logsRoot.showCopyConfirmation("Teknik kayıtlar temizlendi.")
        }
        Text {
            width: parent.width
            wrapMode: Text.WordWrap
            textFormat: Text.PlainText
            color: theme.textSecondary
            text: "Teknik tanılama kayıtları kalıcı olarak temizlenecek. Sistem günlükleri (journalctl) etkilenmez."
        }
    }
}

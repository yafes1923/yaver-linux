import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Otomasyon ve Görevler — Muhafız tasarım standardına uyumlu merkezi yönetim ekranı.
// Siyah #080808 arka plan, antrasit #191919 kartlar, camgöbeği #22D3EE vurgu.
Item {
    id: root
    objectName: "automationPage"
    Theme { id: theme }

    // 0: Görevler, 1: Çalışma Geçmişi
    property int activeTab: 0
    property int steamProductFilter: 0
    property int steamOfferFilter: 0
    property bool steamLinuxOnly: false
    property bool hideNotifiedSteamOffers: false
    readonly property bool hasSteamResults: allTasks.some(task =>
        (task.cards || task.result_items || []).some(item => root.isSteamResult(item)))

    function isSteamResult(item) {
        return String(item.url || "").indexOf("https://store.steampowered.com/app/") === 0
    }

    function showResult(item) {
        if (!isSteamResult(item)) return true
        const product = String(item.official_app_type || "")
        if (steamProductFilter === 1 && product !== "game") return false
        if (steamProductFilter === 2 && !(["dlc", "mod"].includes(product))) return false
        if (steamOfferFilter && item.offer_kind !== ["", "free_to_keep", "free_weekend", "free_to_play"][steamOfferFilter])
            return false
        if (steamLinuxOnly && item.linux_native !== true) return false
        return !hideNotifiedSteamOffers || !item.previously_notified
    }

    function campaignLabel(kind) {
        switch (kind) {
        case "free_to_keep": return "Süreli ücretsiz edinme"
        case "free_weekend": return "Ücretsiz hafta sonu"
        case "free_to_play": return "Kalıcı ücretsiz"
        default: return "Doğrulanmamış kampanya"
        }
    }

    function isUnverifiedSteamOffer(item) {
        if (!isSteamResult(item)) return false
        const k = String(item.offer_kind || "")
        return k !== "free_to_keep" && k !== "free_weekend" && k !== "free_to_play"
    }
    property string taskFilter: "all"       // "all" | "active" | "paused" | "attention"
    property string runFilter: "all"        // "all" | "result" | "failed"
    property bool showCreateForm: false
    property string editingTaskId: ""
    property string pendingDeleteTaskId: ""
    property string pendingDeleteTaskTitle: ""

    readonly property var allTasks: (backend && backend.automation) ? (backend.automation.tasks || []) : []
    readonly property var allRuns: (backend && backend.automation) ? (backend.automation.runs || []) : []

    readonly property int activeTaskCount: {
        var n = 0
        for (var i = 0; i < allTasks.length; i++)
            if (allTasks[i].enabled && allTasks[i].status !== "paused" && allTasks[i].status !== "cancelled") n++
        return n
    }
    readonly property int pausedTaskCount: {
        var n = 0
        for (var i = 0; i < allTasks.length; i++)
            // Cancelled/finished tasks are not "paused" (2026-12-13: 3 cancelled tasks were counted here).
            if (allTasks[i].status === "paused" || (!allTasks[i].enabled && allTasks[i].status === "active")) n++
        return n
    }
    readonly property int attentionTaskCount: {
        var n = 0
        for (var i = 0; i < allTasks.length; i++) {
            var st = allTasks[i].status || ""
            if (st === "failed" || st === "awaiting_approval") n++
        }
        return n
    }
    readonly property int failedRunCount: {
        var n = 0
        for (var i = 0; i < allRuns.length; i++)
            if (allRuns[i].status === "failed") n++
        return n
    }

    readonly property var filteredTasks: {
        if (taskFilter === "all") return allTasks
        var out = []
        for (var i = 0; i < allTasks.length; i++) {
            var t = allTasks[i]
            var isPaused = t.status === "paused" || (!t.enabled && t.status === "active")
            var isAtt = t.status === "failed" || t.status === "awaiting_approval"
            if (taskFilter === "active" && !isPaused && t.status !== "cancelled") out.push(t)
            else if (taskFilter === "paused" && isPaused) out.push(t)
            else if (taskFilter === "attention" && isAtt) out.push(t)
        }
        return out
    }

    readonly property var runGroups: (backend && backend.automation) ? (backend.automation.runGroups || []) : []
    readonly property int resultRunCount: runGroups.filter(g => g.kind === "result").length
    readonly property var filteredRuns: runFilter === "all" ? runGroups : runGroups.filter(g => g.kind === runFilter)

    readonly property var scheduleModes: [
        { key: "immediate",   label: "Hemen" },
        { key: "once",        label: "Tek Seferlik" },
        { key: "daily",       label: "Günlük" },
        { key: "weekly",      label: "Haftalık" },
        { key: "monthly",     label: "Aylık" },
        { key: "interval",    label: "Belirli Aralıkla" },
        { key: "conditional", label: "Koşullu" },
        { key: "every_login", label: "Her oturum açılışında" },
        { key: "first_login_of_day", label: "Günün ilk oturum açılışında" }
    ]
    readonly property var onceSubModes: [
        { key: "datetime", label: "Belirli Tarih ve Saat" },
        { key: "delay",    label: "Süre Sonra" }
    ]
    readonly property var durationUnits: [
        { key: "seconds", label: "Saniye" },
        { key: "minutes", label: "Dakika" },
        { key: "hours",   label: "Saat" },
        { key: "days",    label: "Gün" }
    ]
    readonly property var conditionMetrics: [
        { key: "cpu_temp_c",     label: "İşlemci sıcaklığı (°C)" },
        { key: "gpu_edge_c",     label: "Ekran kartı sıcaklığı (°C)" },
        { key: "nvme_temp_c",    label: "NVMe disk sıcaklığı (°C)" },
        { key: "disk_root_pct",  label: "Disk kullanımı (%)" },
        { key: "ram_percent",    label: "Bellek kullanımı (%)" },
        { key: "cpu_percent",    label: "İşlemci kullanımı (%)" },
        { key: "network_online", label: "Ağ bağlantısı çevrimiçi" }
    ]
    readonly property var conditionOps: [
        { key: ">=", label: "Büyük veya eşit (>=)" },
        { key: ">",  label: "Büyük (>)" },
        { key: "<=", label: "Küçük veya eşit (<=)" },
        { key: "<",  label: "Küçük (<)" }
    ]
    readonly property var weekdayNames: ["Pzt", "Sal", "Çar", "Per", "Cum", "Cmt", "Paz"]
    property var selectedWeekdays: [0]

    component SourceGrid: GridLayout {
        required property var entries
        Layout.fillWidth: true
        columns: width > 1000 ? 4 : width > 720 ? 3 : width > 460 ? 2 : 1
        rowSpacing: 10
        columnSpacing: 10
        Repeater {
            model: entries
            delegate: Rectangle {
                id: article
                required property var modelData
                required property int index
                readonly property color badgeInk: root.itemTypeColor(modelData.item_type)
                readonly property string resolvedCoverUrl: {
                    var direct = String(modelData.image_url || "").trim()
                    if (direct.indexOf("https://") === 0) return direct
                    var app = /^https:\/\/store[.]steampowered[.]com\/app\/([0-9]{1,12})(?:\/|$)/.exec(String(modelData.url || ""))
                    return app ? ("https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/" + app[1] + "/header.jpg") : ""
                }
                readonly property string domainLabel: {
                    if (String(modelData.url || "").indexOf("https://store.steampowered.com/") === 0) return "" // düğme zaten "Mağazada aç"
                    if (modelData.source_domain) return String(modelData.source_domain)
                    var parts = String(modelData.url || "").split("/")
                    return parts.length > 2 ? String(parts[2]).replace(/^www\./, "") : ""
                }
                readonly property string dateLabel: {
                    var raw = String(modelData.published || "").trim()
                    if (!raw) return ""
                    var d = new Date(raw)
                    if (isNaN(d.getTime())) return raw.slice(0, 10)
                    return d.toLocaleDateString(Qt.locale("tr_TR"), "d MMMM yyyy")
                }
                readonly property int extraCount: Array.isArray(modelData.extra_sources) ? modelData.extra_sources.length : 0
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.preferredWidth: 1
                implicitHeight: story.implicitHeight + 24
                color: theme.surfaceAlt
                radius: 10
                border.width: 1
                border.color: modelData.is_new ? theme.accentBorder : theme.borderSubtle
                ColumnLayout {
                    id: story
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                    spacing: 7
                    // Real cover image ONLY when a verified image actually loads (zero giant fake date/placeholder boxes!)
                    Rectangle {
                        Layout.fillWidth: true
                        visible: article.resolvedCoverUrl.length > 0 && cover.status === Image.Ready
                        implicitHeight: visible ? Math.round(width * 215 / 460) : 0
                        radius: 8
                        color: theme.surface
                        clip: true
                        Image {
                            id: cover
                            property bool triedHeaderFallback: false
                            anchors.fill: parent
                            source: article.resolvedCoverUrl
                            sourceSize.width: 920; mipmap: true
                            asynchronous: true
                            fillMode: Image.PreserveAspectFit
                            onStatusChanged: {
                                if (status === Image.Error && !triedHeaderFallback) {
                                    triedHeaderFallback = true
                                    var app = /^https:\/\/store[.]steampowered[.]com\/app\/([0-9]{1,12})(?:\/|$)/.exec(String(modelData.url || ""))
                                    if (app) {
                                        var fb = "https://shared.fastly.steamstatic.com/store_item_assets/steam/apps/" + app[1] + "/header.jpg"
                                        if (String(source) !== fb) source = fb
                                    }
                                }
                            }
                        }
                    }
                    // Clean metadata row: source domain + readable Turkish date + campaign/new badge
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 6
                        Rectangle {
                            visible: Boolean(modelData.is_new) && modelData.offer_kind !== "free_to_play"
                            radius: 5; implicitHeight: 18; implicitWidth: newTagTxt.implicitWidth + 10
                            color: Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.16)
                            Text { id: newTagTxt; anchors.centerIn: parent; text: "Yeni"; color: theme.accent; font.pixelSize: 12; font.weight: Font.DemiBold }
                        }
                        Rectangle {
                            visible: root.isUnverifiedSteamOffer(modelData)
                            radius: 5; implicitHeight: 18; implicitWidth: unvTagTxt.implicitWidth + 10
                            color: Qt.rgba(theme.warning.r, theme.warning.g, theme.warning.b, 0.14)
                            Text { id: unvTagTxt; anchors.centerIn: parent; text: "Doğrulanmadı"; color: theme.warning; font.pixelSize: 12; font.weight: Font.DemiBold }
                        }
                        Rectangle {
                            visible: {
                                var lbl = root.itemTypeLabel(modelData)
                                return Boolean(lbl && lbl !== "Gelişme" && lbl !== "Kaynak" && lbl !== "Haber")
                            }
                            radius: 5; implicitHeight: 18; implicitWidth: kindTagTxt.implicitWidth + 10
                            color: Qt.rgba(article.badgeInk.r, article.badgeInk.g, article.badgeInk.b, 0.14)
                            Text { id: kindTagTxt; anchors.centerIn: parent; text: root.itemTypeLabel(modelData); color: article.badgeInk; font.pixelSize: 12; font.weight: Font.DemiBold }
                        }
                        Text {
                            Layout.fillWidth: true
                            text: [article.domainLabel, article.extraCount > 0 ? ("+" + article.extraCount + " kaynak") : "", article.dateLabel].filter(Boolean).join(" · ")
                            color: theme.muted; font.pixelSize: 12; elide: Text.ElideRight; textFormat: Text.PlainText
                        }
                    }
                    Text {
                        Layout.fillWidth: true
                        text: modelData.title || "Sonuç"
                        color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold; lineHeight: 1.25
                        wrapMode: Text.Wrap; textFormat: Text.PlainText
                    }
                    Text {
                        Layout.fillWidth: true
                        visible: Boolean(modelData.snippet)
                        text: modelData.snippet || ""
                        color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.Wrap
                        maximumLineCount: article.more ? 40 : 3; elide: Text.ElideRight; textFormat: Text.PlainText
                        id: excerpt
                    }
                    Text {
                        Layout.fillWidth: true
                        text: {
                            const steam = root.isSteamResult(modelData)
                            const parts = []
                            if (steam) {
                                parts.push(root.campaignLabel(modelData.offer_kind))
                                if (modelData.linux_native === true)
                                    parts.push("Linux")
                            }
                            const end = new Date(modelData.ends_at || "")
                            if (!isNaN(end.getTime()) && (!steam || modelData.ends_at_source))
                                parts.push("Bitiş " + Qt.formatDateTime(end, "dd.MM.yyyy HH:mm"))
                            else if (steam && modelData.offer_kind !== "free_to_play")
                                parts.push("Bitiş doğrulanmadı")
                            return parts.join(" · ")
                        }
                        visible: text.length > 0
                        color: theme.warning; font.pixelSize: 12; font.weight: Font.Medium; wrapMode: Text.Wrap; textFormat: Text.PlainText
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 6
                        ActionButton {
                            visible: Boolean(modelData.url)
                            compact: true; quiet: true
                            text: String(modelData.url || "").indexOf("store.steampowered.com") >= 0 ? "Mağazada aç ↗" : "Kaynağı aç ↗"
                            hint: modelData.url || ""
                            onClicked: backend.openSource(modelData.url)
                        }
                        ActionButton {
                            visible: excerpt.truncated || article.more
                            compact: true; quiet: true
                            text: article.more ? "Daralt" : "Devamı"
                            onClicked: article.more = !article.more
                        }
                    }
                }
                property bool more: false
            }
        }
    }

    function itemTypeLabel(item) {
        if (!item) return ""
        if (item.item_type_label_tr) return String(item.item_type_label_tr)
        var t = String(item.item_type || "")
        if (t === "permanent_free") return "Süreli ücretsiz edinme"
        if (t === "free_to_play") return "Kalıcı ücretsiz"
        if (t === "base_game") return "Ana Oyun"
        if (t === "dlc") return "DLC / Ek Paket"
        if (t === "demo") return "Demo"
        if (t === "temporary_free") return "Geçici Ücretsiz Erişim"
        if (t === "price") return "Fiyat"
        if (t === "news") return "Haber"
        if (t === "research") return "Kaynak"
        return ""
    }
    function itemTypeColor(itemType) {
        var t = String(itemType || "")
        if (t === "permanent_free") return theme.success
        if (t === "free_to_play") return theme.muted
        if (t === "base_game" || t === "dlc") return theme.info
        if (t === "temporary_free") return theme.warning
        if (t === "demo") return theme.muted
        if (t === "price") return theme.accent
        return theme.accent
    }
    function currentScheduleKey() {
        var idx = scheduleModeCombo.currentIndex
        return (idx >= 0 && idx < scheduleModes.length) ? scheduleModes[idx].key : "once"
    }
    function currentOnceSubKey() {
        var idx = onceModeCombo.currentIndex
        return (idx >= 0 && idx < onceSubModes.length) ? onceSubModes[idx].key : "datetime"
    }
    function currentUnitKey() {
        var idx = durationUnitCombo.currentIndex
        return (idx >= 0 && idx < durationUnits.length) ? durationUnits[idx].key : "minutes"
    }
    function currentMetricKey() {
        var idx = conditionMetricCombo.currentIndex
        return (idx >= 0 && idx < conditionMetrics.length) ? conditionMetrics[idx].key : "cpu_temp_c"
    }
    function currentOpKey() {
        var idx = conditionOpCombo.currentIndex
        return (idx >= 0 && idx < conditionOps.length) ? conditionOps[idx].key : ">="
    }
    function toggleWeekday(dayIdx) {
        var arr = selectedWeekdays.slice()
        var pos = arr.indexOf(dayIdx)
        if (pos >= 0) { if (arr.length > 1) arr.splice(pos, 1) }
        else { arr.push(dayIdx); arr.sort() }
        selectedWeekdays = arr
    }
    function defaultDateStr() {
        var d = new Date()
        return String(d.getDate()).padStart(2, "0") + "." + String(d.getMonth() + 1).padStart(2, "0") + "." + d.getFullYear()
    }
    function defaultTimeStr() {
        var d = new Date(Date.now() + 10 * 60 * 1000)
        return String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0")
    }
    function resetForm() {
        root.editingTaskId = ""
        taskTitleInput.text = ""
        taskDescInput.text = ""
        scheduleModeCombo.currentIndex = 1
        onceModeCombo.currentIndex = 1
        misfireCombo.currentIndex = 0
        dateInput.text = defaultDateStr()
        timeInput.text = defaultTimeStr()
        durationValueInput.text = "5"
        durationUnitCombo.currentIndex = 1
        dayOfMonthInput.text = "1"
        root.selectedWeekdays = [0]
        conditionMetricCombo.currentIndex = 0
        conditionOpCombo.currentIndex = 0
        conditionThresholdInput.text = "85"
        notifyDesktopCheck.checked = true
        notifySpokenCheck.checked = false
    }
    function loadTaskIntoForm(task) {
        root.editingTaskId = task.id || ""
        taskTitleInput.text = task.title || ""
        taskDescInput.text = task.description || ""
        notifyDesktopCheck.checked = Boolean(task.notify_desktop)
        notifySpokenCheck.checked = Boolean(task.notify_spoken)
        var sched = task.schedule || {}
        var cond = task.condition || {}
        var kind = (cond && cond.metric) ? "conditional" : (sched.kind || "once")
        var modeIdx = 1
        for (var i = 0; i < scheduleModes.length; i++) {
            if (scheduleModes[i].key === kind) { modeIdx = i; break }
        }
        scheduleModeCombo.currentIndex = modeIdx
        misfireCombo.currentIndex = task.misfire_policy === "skip" ? 1 : 0
        timeInput.text = sched.time_hhmm || defaultTimeStr()
        dateInput.text = defaultDateStr()
        root.selectedWeekdays = (kind === "weekly" && sched.days_of_week && sched.days_of_week.length > 0)
            ? sched.days_of_week.slice() : [0]
        dayOfMonthInput.text = String(sched.day_of_month || 1)
        var sec = parseInt(sched.interval_seconds || sched.delay_seconds || 300)
        if (sec >= 86400 && sec % 86400 === 0) { durationValueInput.text = String(sec / 86400); durationUnitCombo.currentIndex = 3 }
        else if (sec >= 3600 && sec % 3600 === 0) { durationValueInput.text = String(sec / 3600); durationUnitCombo.currentIndex = 2 }
        else if (sec >= 60 && sec % 60 === 0) { durationValueInput.text = String(sec / 60); durationUnitCombo.currentIndex = 1 }
        else { durationValueInput.text = String(Math.max(5, sec)); durationUnitCombo.currentIndex = 0 }
        if (cond && cond.metric) {
            for (var m = 0; m < conditionMetrics.length; m++)
                if (conditionMetrics[m].key === cond.metric) { conditionMetricCombo.currentIndex = m; break }
            for (var o = 0; o < conditionOps.length; o++)
                if (conditionOps[o].key === (cond.op || ">=")) { conditionOpCombo.currentIndex = o; break }
            if (cond.threshold !== undefined) conditionThresholdInput.text = String(cond.threshold)
        }
        root.activeTab = 0
        root.showCreateForm = true
    }

    function statusColor(st) {
        if (st === "active" || st === "completed") return theme.success
        if (st === "critical" || st === "failed") return theme.danger
        if (st === "awaiting_approval" || st === "deferred_quota" || st === "deferred_offline") return theme.warning
        if (st === "paused" || st === "cancelled" || st === "skipped_misfire") return theme.muted
        return theme.accent
    }
    function categoryColor(cat) {
        if (cat === "research") return theme.accent
        if (cat === "monitor") return theme.warning
        if (cat === "workflow") return theme.success
        return theme.textSecondary
    }
    function categoryIcon(cat) {
        if (cat === "research") return "globe"
        if (cat === "monitor") return "pulse"
        if (cat === "workflow") return "layers"
        return "clock"
    }
    function categoryLabel(item) {
        if (item && item.task_category_label_tr) return item.task_category_label_tr
        var map = { "one_time": "Tek Seferlik", "recurring": "Yinelenen", "conditional": "Koşullu", "workflow": "İş Akışı" }
        return map[item ? item.task_type : ""] || "Görev"
    }
    function statusLabel(st) {
        var map = {
            "active": "Aktif", "paused": "Duraklatıldı", "completed": "Tamamlandı",
            "failed": "Başarısız", "cancelled": "İptal Edildi", "awaiting_approval": "Onay Bekliyor",
            "deferred_offline": "Çevrimdışı", "deferred_quota": "Ertelendi", "running": "Çalışıyor",
            "skipped_misfire": "Atlandı"
        }
        return map[st] || st || "Aktif"
    }
    function formatDuration(ms) {
        var v = Number(ms || 0)
        if (v >= 60000) return (v / 60000).toFixed(1) + " dk"
        if (v >= 1000) return (v / 1000).toFixed(1) + " sn"
        return v + " ms"
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 14

        // ---- TOP NAVIGATION TABS (Görevler vs Çalışma Geçmişi) ----
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            Flow {
                Layout.fillWidth: true
                spacing: 8
                TabAction {
                    objectName: "automationTabTasks"
                    text: root.allTasks.length > 0 ? ("Görevler (" + root.allTasks.length + ")") : "Görevler"
                    selected: root.activeTab === 0
                    onClicked: root.activeTab = 0
                }
                TabAction {
                    objectName: "automationTabHistory"
                    text: root.allRuns.length > 0 ? ("Çalışma Geçmişi (" + root.allRuns.length + ")") : "Çalışma Geçmişi"
                    selected: root.activeTab === 1
                    onClicked: root.activeTab = 1
                }
            }
            ActionButton {
                objectName: "automationRefreshBtn"
                compact: true; quiet: true
                glyph: "refresh"
                text: "Yenile"
                onClicked: backend.automation.refresh()
            }
        }

        // Compact status feedback strip (strictly automation-only; never Muhafız security feeds)
        StatusBadge {
            objectName: "automationStatusStrip"
            Layout.fillWidth: true
            visible: backend.automation.automationStatusMessage !== ""
            tone: backend.automation.automationStatusMessage.indexOf("başarısız") >= 0 || backend.automation.automationStatusMessage.indexOf("oluşturulamadı") >= 0 ? "error" : backend.automation.automationStatusMessage.indexOf("Rahatsız Etme") >= 0 ? "warning" : "success"
            text: backend.automation.automationStatusMessage
            // An outcome stays long enough to be read, a failure longer, and then leaves
            onTextChanged: statusLeaves.restart()
            Timer {
                id: statusLeaves
                interval: parent.tone === "success" ? 6000 : 15000
                running: parent.visible
                onTriggered: backend.automation.dismissAutomationStatus()
            }
        }

        // ---- TAB 0: GÖREVLER ----
        UiScrollView {
            id: tasksScroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            visible: root.activeTab === 0

            ColumnLayout {
                width: Math.max(360, tasksScroll.availableWidth - 6)
                spacing: 14

                // Muhafız-style Top Automation Management Hero Card
                SurfaceCard {
                    id: automationHeroCard
                    objectName: "automationHeroCard"
                    Layout.fillWidth: true
                    implicitHeight: heroCol.implicitHeight + 24
                    radius: theme.radiusCard

                    ColumnLayout {
                        id: heroCol
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12; leftMargin: 16; rightMargin: 16 }
                        spacing: 16

                        // 1. Top row: icon + title + concise description + New Task CTA
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 14
                            readonly property bool timerOn: Boolean(backend.automation.timerStatus.active && !backend.automation.timerStatus.discovery_only)

                            Rectangle {
                                width: 36; height: 36; radius: 10
                                Layout.alignment: Qt.AlignVCenter
                                readonly property color tone: parent.timerOn ? theme.success : theme.accent
                                color: Qt.rgba(tone.r, tone.g, tone.b, 0.14)
                                border.width: 1.5
                                border.color: Qt.rgba(tone.r, tone.g, tone.b, 0.42)
                                LineIcon {
                                    anchors.centerIn: parent
                                    width: 18; height: 18
                                    kind: "tasks"
                                    ink: parent.tone
                                }
                            }

                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 3
                                Text {
                                    Layout.fillWidth: true
                                    text: parent.parent.timerOn ? "Arka planda çalışıyor" : "Yalnız Yaver açıkken çalışır"
                                    color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold
                                    wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: backend.automation.timerStatus.other_profile
                                        ? (backend.automation.timerStatus.note_tr || "Arka plan zamanlayıcısı başka bir profile ait.")
                                        : parent.parent.timerOn
                                            ? "Zamanı gelen görevler Yaver kapalıyken de çalışır."
                                            : "Kapalıyken de çalışmaları için arka plan zamanlayıcısını açın."
                                    color: theme.textSecondary; font.pixelSize: 13
                                    wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                }
                            }

                            PillSwitch {
                                objectName: "backgroundTimerSwitch"
                                enabled: !Boolean(backend.automation.timerStatus.other_profile)
                                checked: Boolean(backend.automation.timerStatus.active && !backend.automation.timerStatus.discovery_only)
                                Accessible.name: "Arka plan zamanlayıcısı"
                                onToggled: backend.automation.setBackgroundTimer(checked)
                            }
                            ActionButton {
                                text: "Yaver ile incele"
                                quiet: true
                                enabled: !backend.busy
                                onClicked: backend.inspectAppContext("automation", "tasks")
                            }
                            ActionButton {
                                objectName: "newTaskButton"
                                accentFill: !root.showCreateForm
                                quiet: root.showCreateForm
                                glyph: root.showCreateForm ? "close" : "plus"
                                text: root.showCreateForm ? "Formu Kapat" : "Yeni Görev"
                                onClicked: {
                                    if (!root.showCreateForm) root.resetForm()
                                    root.showCreateForm = !root.showCreateForm
                                }
                            }
                        }

                        // 4. Inline Create / Edit Form (clean inset panel)
                        Rectangle {
                            visible: root.showCreateForm
                            Layout.fillWidth: true
                            implicitHeight: formCol.implicitHeight + 32
                            radius: 12
                            color: theme.background
                            border.color: theme.accentBorder

                            ColumnLayout {
                                id: formCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
                                spacing: 12

                                RowLayout {
                                    Layout.fillWidth: true
                                    Text {
                                        Layout.fillWidth: true
                                        text: root.editingTaskId !== "" ? "Görevi Düzenle" : "Yeni Otomasyon Görevi"
                                        color: theme.accent; font.pixelSize: 15; font.weight: Font.DemiBold
                                    }
                                    ActionButton {
                                        compact: true; quiet: true
                                        text: "Vazgeç"
                                        onClicked: { root.resetForm(); root.showCreateForm = false }
                                    }
                                }

                                GridLayout {
                                    Layout.fillWidth: true
                                    columns: automationHeroCard.width >= 680 ? 2 : 1
                                    columnSpacing: 12; rowSpacing: 10
                                    SettingInput {
                                        id: taskTitleInput
                                        objectName: "taskTitleInput"
                                        Layout.fillWidth: true
                                        placeholderText: "Görev başlığı (örn. Günlük Linux Haber Özeti)"
                                    }
                                    RowLayout {
                                        Layout.fillWidth: true; spacing: 8
                                        Text { text: "Zamanlama"; color: theme.muted; font.pixelSize: 12 }
                                        UiCombo { label: "Zamanlama"
                                            id: scheduleModeCombo
                                            objectName: "scheduleModeCombo"
                                            Layout.fillWidth: true
                                            model: root.scheduleModes.map(function(x) { return x.label })
                                            currentIndex: 1
                                        }
                                    }
                                }

                                SettingInput {
                                    id: taskDescInput
                                    objectName: "taskDescInput"
                                    Layout.fillWidth: true
                                    placeholderText: "Açıklama, araştırma konusu veya hatırlatma metni"
                                }

                                Text {
                                    visible: root.currentScheduleKey() === "immediate"
                                    text: "Görev kaydedildiği anda hemen çalıştırılır."
                                    color: theme.textSecondary; font.pixelSize: 12
                                }

                                Flow {
                                    Layout.fillWidth: true
                                    spacing: 10
                                    visible: root.currentScheduleKey() === "once"
                                    Row {
                                        spacing: 8
                                        Text { text: "Çalışma şekli"; color: theme.muted; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter }
                                        UiCombo { label: "Çalışma şekli"
                                            id: onceModeCombo; objectName: "onceModeCombo"
                                            model: root.onceSubModes.map(function(x) { return x.label })
                                            currentIndex: 1; implicitWidth: 185
                                        }
                                    }
                                    Row {
                                        spacing: 8
                                        visible: root.currentOnceSubKey() === "datetime"
                                        Text { text: "Tarih"; color: theme.muted; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter }
                                        SettingInput { id: dateInput; objectName: "dateInput"; implicitWidth: 125; text: root.defaultDateStr(); placeholderText: "GG.AA.YYYY" }
                                    }
                                }

                                Flow {
                                    Layout.fillWidth: true; spacing: 6
                                    visible: root.currentScheduleKey() === "weekly"
                                    Text { text: "Günler:"; color: theme.muted; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter }
                                    Repeater {
                                        model: root.weekdayNames
                                        delegate: ActionButton {
                                            required property int index
                                            required property string modelData
                                            objectName: "weekdayBtn_" + index
                                            compact: true
                                            text: modelData
                                            selected: root.selectedWeekdays.indexOf(index) >= 0
                                            onClicked: root.toggleWeekday(index)
                                        }
                                    }
                                }

                                RowLayout {
                                    visible: root.currentScheduleKey() === "monthly"
                                    Layout.fillWidth: true; spacing: 8
                                    Text { text: "Ayın günü (1–31)"; color: theme.muted; font.pixelSize: 12 }
                                    SettingInput { id: dayOfMonthInput; objectName: "dayOfMonthInput"; implicitWidth: 74; text: "1" }
                                    Item { Layout.fillWidth: true }
                                }

                                RowLayout {
                                    visible: (root.currentScheduleKey() === "once" && root.currentOnceSubKey() === "datetime")
                                          || root.currentScheduleKey() === "daily"
                                          || root.currentScheduleKey() === "weekly"
                                          || root.currentScheduleKey() === "monthly"
                                    Layout.fillWidth: true; spacing: 8
                                    Text { text: "Saat (TSİ)"; color: theme.muted; font.pixelSize: 12 }
                                    SettingInput { id: timeInput; objectName: "timeInput"; implicitWidth: 96; text: "09:00"; placeholderText: "SS:DD" }
                                    Item { Layout.fillWidth: true }
                                }

                                Flow {
                                    visible: root.currentScheduleKey() === "conditional"
                                    Layout.fillWidth: true; spacing: 8
                                    UiCombo { label: "Koşul ölçümü"; id: conditionMetricCombo; objectName: "conditionMetricCombo"; model: root.conditionMetrics.map(function(x) { return x.label }); implicitWidth: 210 }
                                    UiCombo { label: "Koşul karşılaştırması"; id: conditionOpCombo; objectName: "conditionOpCombo"; visible: root.currentMetricKey() !== "network_online"; model: root.conditionOps.map(function(x) { return x.label }); implicitWidth: 165 }
                                    SettingInput { id: conditionThresholdInput; objectName: "conditionThresholdInput"; visible: root.currentMetricKey() !== "network_online"; implicitWidth: 80; text: "85"; placeholderText: "Eşik" }
                                }

                                Flow {
                                    visible: (root.currentScheduleKey() === "once" && root.currentOnceSubKey() === "delay")
                                          || root.currentScheduleKey() === "interval"
                                          || root.currentScheduleKey() === "conditional"
                                    Layout.fillWidth: true; spacing: 8
                                    Text {
                                        text: root.currentScheduleKey() === "conditional" ? "Kontrol aralığı"
                                            : (root.currentScheduleKey() === "interval" ? "Tekrar aralığı" : "Bekleme süresi")
                                        color: theme.muted; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter
                                    }
                                    SettingInput { id: durationValueInput; objectName: "durationValueInput"; implicitWidth: 82; text: "5" }
                                    UiCombo { label: "Süre birimi"; id: durationUnitCombo; objectName: "durationUnitCombo"; model: root.durationUnits.map(function(x) { return x.label }); currentIndex: 1; implicitWidth: 120 }
                                }

                                RowLayout {
                                    visible: root.currentScheduleKey() !== "immediate"
                                    Layout.fillWidth: true; spacing: 8
                                    Text { text: "Kaçırılan çalışma"; color: theme.muted; font.pixelSize: 12 }
                                    UiCombo { label: "Kaçırılan çalışma"
                                        id: misfireCombo; objectName: "misfireCombo"
                                        model: ["İlk fırsatta bir kez çalıştır", "Atla"]
                                        currentIndex: 0; Layout.fillWidth: true
                                    }
                                }

                                Flow {
                                    Layout.fillWidth: true; spacing: 12
                                    UiCheck { id: notifyDesktopCheck; objectName: "notifyDesktopCheck"; text: "Masaüstü bildirimi"; checked: true }
                                    UiCheck { id: notifySpokenCheck; objectName: "notifySpokenCheck"; text: "Sesli bildirim"; checked: false }
                                }

                                RowLayout {
                                    Layout.fillWidth: true
                                    Item { Layout.fillWidth: true }
                                    ActionButton {
                                        objectName: "saveTaskButton"
                                        accentFill: true
                                        glyph: "check"
                                        text: root.editingTaskId !== "" ? "Değişiklikleri Kaydet" : "Görevi Kaydet"
                                        onClicked: {
                                            var payload = {
                                                title: taskTitleInput.text,
                                                description: taskDescInput.text,
                                                schedule_mode: root.currentScheduleKey(),
                                                misfire_policy: misfireCombo.currentIndex === 1 ? "skip" : "run_once",
                                                once_mode: root.currentOnceSubKey(),
                                                date_iso: dateInput.text,
                                                time_hhmm: timeInput.text,
                                                days_of_week: root.selectedWeekdays,
                                                day_of_month: parseInt(dayOfMonthInput.text || "1"),
                                                duration_value: parseInt(durationValueInput.text || "5"),
                                                duration_unit: root.currentUnitKey(),
                                                condition_metric: root.currentMetricKey(),
                                                condition_op: root.currentOpKey(),
                                                condition_threshold: parseFloat(conditionThresholdInput.text || "85"),
                                                notify_desktop: notifyDesktopCheck.checked,
                                                notify_spoken: notifySpokenCheck.checked
                                            }
                                            if (root.editingTaskId !== "") {
                                                backend.automation.editTaskFromForm(root.editingTaskId, JSON.stringify(payload))
                                                root.editingTaskId = ""
                                            } else {
                                                backend.automation.createTaskFromForm(JSON.stringify(payload))
                                            }
                                            root.resetForm()
                                            root.showCreateForm = false
                                        }
                                    }
                                }
                            }
                        }
                    }
                }

                // ---- COMPACT FILTER BAR (Replaces oversized 4-tile KPI counter cards) ----
                Flow {
                    objectName: "automationSummaryRow"
                    visible: root.taskFilter !== "all" || (root.allTasks.length > 1 && (root.pausedTaskCount > 0 || root.attentionTaskCount > 0))
                    Layout.fillWidth: true
                    spacing: 8

                    TabAction {
                        chip: true
                        objectName: "autoStatTotal"
                        text: "Tümü (" + root.allTasks.length + ")"
                        selected: root.taskFilter === "all"
                        onClicked: root.taskFilter = "all"
                    }
                    TabAction {
                        chip: true
                        objectName: "autoStatActive"
                        text: "Aktif (" + root.activeTaskCount + ")"
                        selected: root.taskFilter === "active"
                        onClicked: root.taskFilter = (root.taskFilter === "active" ? "all" : "active")
                    }
                    TabAction {
                        chip: true
                        objectName: "autoStatPaused"
                        text: "Duraklatılan (" + root.pausedTaskCount + ")"
                        selected: root.taskFilter === "paused"
                        onClicked: root.taskFilter = (root.taskFilter === "paused" ? "all" : "paused")
                    }
                    TabAction {
                        chip: true
                        objectName: "autoStatAttention"
                        visible: root.attentionTaskCount > 0 || root.taskFilter === "attention"
                        text: "Dikkat (" + root.attentionTaskCount + ")"
                        selected: root.taskFilter === "attention"
                        onClicked: root.taskFilter = (root.taskFilter === "attention" ? "all" : "attention")
                    }
                }

                // ---- MODERN TASK CARDS ----
                EmptyState {
                    visible: root.filteredTasks.length === 0
                    Layout.fillWidth: true
                    glyph: "tasks"
                    text: root.allTasks.length === 0
                        ? "Henüz kayıtlı otomasyon görevi yok. 'Yeni Görev' düğmesinden veya sohbetten doğal Türkçe ile oluşturabilirsiniz."
                        : "Bu filtrede gösterilecek görev bulunmuyor."
                }

                SurfaceCard {
                    visible: root.hasSteamResults
                    Layout.fillWidth: true
                    implicitHeight: steamFilters.implicitHeight + 24

                    ColumnLayout {
                        id: steamFilters
                        anchors.fill: parent
                        anchors.margins: 12
                        Text { text: "Steam sonuçları"; color: theme.text; font.pixelSize: 15 }
                        GridLayout {
                            Layout.fillWidth: true
                            columns: width >= 580 ? 2 : 1
                            UiCombo {
                                objectName: "steamProductFilter"
                                label: "Steam ürün türü"
                                Layout.fillWidth: true
                                model: ["Tüm ürünler", "Ana oyun", "DLC ve mod"]
                                currentIndex: root.steamProductFilter
                                onActivated: root.steamProductFilter = currentIndex
                            }
                            UiCombo {
                                objectName: "steamOfferFilter"
                                label: "Steam kampanya türü"
                                Layout.fillWidth: true
                                model: ["Tüm ücretsiz teklifler", "Kalıcı lisans kampanyası", "Ücretsiz hafta sonu", "Her zaman ücretsiz"]
                                currentIndex: root.steamOfferFilter
                                onActivated: root.steamOfferFilter = currentIndex
                            }
                        }
                        UiSwitch {
                            objectName: "steamLinuxOnly"
                            text: "Yalnızca yerel Linux desteği doğrulananlar"
                            checked: root.steamLinuxOnly
                            onToggled: root.steamLinuxOnly = checked
                        }
                        UiSwitch {
                            objectName: "steamHideNotified"
                            text: "Daha önce bildirilenleri gizle"
                            checked: root.hideNotifiedSteamOffers
                            onToggled: root.hideNotifiedSteamOffers = checked
                        }
                    }
                }

                Repeater {
                    model: root.filteredTasks
                    delegate: SurfaceCard {
                        id: taskCard
                        required property var modelData
                        property bool detailsOpen: false
                        property bool endedOpen: false
                        readonly property var endedItems: modelData.ended_cards || []
                        readonly property bool isTaskActive: Boolean(modelData.enabled && modelData.status !== "paused" && modelData.status !== "cancelled")
                        readonly property var allResultItems: modelData.cards || modelData.result_items || []
                        readonly property var resultItems: allResultItems.filter(item => root.showResult(item))
                        readonly property var newResultItems: Array.isArray(modelData.new_result_items) ? modelData.new_result_items : []
                        readonly property var seenResultItems: Array.isArray(modelData.seen_result_items) ? modelData.seen_result_items : []
                        readonly property int newItemsCount: resultItems.filter(x => x.is_new && x.offer_kind !== "free_to_play").length
                        readonly property int unverifiedSteamCount: resultItems.filter(x => root.isUnverifiedSteamOffer(x)).length
                        readonly property string resultText: modelData.last_error
                            ? ("Hata: " + modelData.last_error)
                            : (modelData.caption || "")
                        readonly property var visibleResultItems: {
                            if (resultItems.length === 0) return []
                            return detailsOpen ? resultItems : resultItems.slice(0, 4)
                        }
                        objectName: "automationTaskCard_" + (modelData.id || "")
                        Layout.fillWidth: true
                        implicitHeight: taskCol.implicitHeight + 32
                        radius: theme.radiusCard
                        opacity: taskCard.isTaskActive ? 1.0 : 0.78
                        border.color: modelData.status === "failed" ? theme.dangerBorder
                            : (modelData.status === "awaiting_approval" ? theme.warning
                            : (taskCard.newItemsCount > 0 ? theme.accentBorder : theme.border))

                        ColumnLayout {
                            id: taskCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
                            spacing: 12

                            // Top row: Icon + Title + Status + New badge + Per-task Switch
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 12

                                Rectangle {
                                    width: 38; height: 38; radius: 11
                                    Layout.alignment: Qt.AlignTop
                                    readonly property color cTone: root.categoryColor(modelData.task_category)
                                    color: Qt.rgba(cTone.r, cTone.g, cTone.b, 0.14)
                                    border.width: 1
                                    border.color: Qt.rgba(cTone.r, cTone.g, cTone.b, 0.34)
                                    LineIcon {
                                        anchors.centerIn: parent
                                        width: 18; height: 18
                                        kind: root.categoryIcon(modelData.task_category)
                                        ink: parent.cTone
                                    }
                                }

                                ColumnLayout {
                                    Layout.fillWidth: true
                                    spacing: 6
                                    RowLayout {
                                        Layout.fillWidth: true
                                        spacing: 8
                                        Text {
                                            Layout.fillWidth: true
                                            Layout.minimumWidth: 0
                                            text: modelData.title || "Görev"
                                            color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold
                                            elide: Text.ElideRight; textFormat: Text.PlainText
                                        }
                                        // New results highlight badge
                                        Rectangle {
                                            visible: taskCard.newItemsCount > 0
                                            radius: 9; implicitHeight: 22; implicitWidth: newBadgeTxt.implicitWidth + 14
                                            color: Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.16)
                                            border.width: 1
                                            border.color: theme.accentBorder
                                            Text {
                                                id: newBadgeTxt
                                                anchors.centerIn: parent
                                                text: "Yeni: " + taskCard.newItemsCount
                                                color: theme.accent; font.pixelSize: 12; font.weight: Font.DemiBold
                                            }
                                        }
                                        // Status pill
                                        Rectangle {
                                            radius: 9; implicitHeight: 22; implicitWidth: stRow.implicitWidth + 14
                                            readonly property color sTone: root.statusColor(modelData.status)
                                            color: Qt.rgba(sTone.r, sTone.g, sTone.b, 0.14)
                                            border.width: 1
                                            border.color: Qt.rgba(sTone.r, sTone.g, sTone.b, 0.38)
                                            Row {
                                                id: stRow; anchors.centerIn: parent; spacing: 5
                                                Rectangle { width: 6; height: 6; radius: 3; anchors.verticalCenter: parent.verticalCenter; color: parent.parent.sTone }
                                                Text { text: root.statusLabel(modelData.status); color: parent.parent.sTone; font.pixelSize: 12; font.weight: Font.DemiBold }
                                            }
                                        }
                                    }

                                    // Separated schedule metadata pills: Kategori, Zamanlama, Son kontrol, Sonraki çalışma
                                    Flow {
                                        Layout.fillWidth: true
                                        spacing: 6

                                        Rectangle {
                                            radius: 7; implicitHeight: 22; implicitWidth: catMetaTxt.implicitWidth + 12
                                            color: theme.background; border.width: 1; border.color: theme.borderSubtle
                                            Text {
                                                id: catMetaTxt; anchors.centerIn: parent
                                                text: root.categoryLabel(modelData) + (modelData.schedule_label ? " · " + modelData.schedule_label : "")
                                                color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText
                                            }
                                        }
                                        Rectangle {
                                            radius: 7; implicitHeight: 22; implicitWidth: lastMetaTxt.implicitWidth + 12
                                            color: theme.background; border.width: 1; border.color: theme.borderSubtle
                                            Text {
                                                id: lastMetaTxt; anchors.centerIn: parent
                                                text: "Son kontrol: " + (modelData.last_run_tr || "Henüz çalışmadı")
                                                color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText
                                            }
                                        }
                                        Rectangle {
                                            radius: 7; implicitHeight: 22; implicitWidth: nextMetaTxt.implicitWidth + 12
                                            color: theme.background; border.width: 1; border.color: theme.borderSubtle
                                            Text {
                                                id: nextMetaTxt; anchors.centerIn: parent
                                                text: modelData.status === "running" ? "Çalışıyor"
                                                    : (modelData.status === "deferred_quota" || modelData.status === "deferred_offline"
                                                        ? "Yeniden değerlendirme: " : "Sonraki çalışma: ") + (modelData.next_run_tr || "Planlanmadı")
                                                color: modelData.next_run_tr ? theme.accent : theme.muted
                                                font.pixelSize: 12; textFormat: Text.PlainText
                                            }
                                        }
                                    }
                                }

                                // Per-task On/Off switch
                                PillSwitch {
                                    objectName: "taskToggle_" + (modelData.id || "")
                                    checked: taskCard.isTaskActive
                                    Accessible.name: (modelData.title || "Görev") + " etkin"
                                    onToggled: {
                                        if (checked) backend.automation.resumeTask(modelData.id)
                                        else backend.automation.pauseTask(modelData.id)
                                    }
                                }
                            }

                            Text {
                                Layout.fillWidth: true
                                visible: taskCard.allResultItems.length > 0 && taskCard.resultItems.length === 0
                                text: "Bu filtrelere uyan sonuç yok."
                                wrapMode: Text.Wrap
                                color: theme.textSecondary
                            }

                            // Structured Modern Result Cards (for all automation types)
                            ColumnLayout {
                                visible: taskCard.visibleResultItems.length > 0
                                Layout.fillWidth: true
                                spacing: 8

                                RowLayout {
                                    Layout.fillWidth: true
                                    spacing: 8
                                    Text {
                                        text: [
                                            taskCard.newItemsCount > 0 ? "Yeni (" + taskCard.newItemsCount + ")" : "",
                                            taskCard.resultItems.length > (taskCard.newItemsCount + taskCard.unverifiedSteamCount)
                                                ? "Doğrulanmış / devam eden (" + (taskCard.resultItems.length - taskCard.newItemsCount - taskCard.unverifiedSteamCount) + ")" : "",
                                            taskCard.unverifiedSteamCount > 0 ? "Doğrulanmadı (" + taskCard.unverifiedSteamCount + ")" : ""
                                        ].filter(Boolean).join("  ·  ")
                                        color: taskCard.newItemsCount > 0 ? theme.accent : theme.textSecondary
                                        font.pixelSize: 12; font.weight: Font.DemiBold
                                    }
                                    Item { Layout.fillWidth: true }
                                    Text {
                                        visible: taskCard.resultItems.length > 4 && !taskCard.detailsOpen
                                        text: "+" + (taskCard.resultItems.length - 4) + " sonuç daha"
                                        color: theme.muted; font.pixelSize: 12
                                    }
                                }

                                Text {
                                    Layout.fillWidth: true
                                    visible: !modelData.last_error && taskCard.resultText.length > 0
                                    text: taskCard.resultText
                                    textFormat: Text.PlainText
                                    wrapMode: Text.Wrap
                                    color: theme.text
                                    font.pixelSize: 15
                                    lineHeight: 1.25
                                }
                                SourceGrid { entries: taskCard.visibleResultItems }
                            }

                            // Biten kampanyalar güncel kartlara karışmaz; kapalı, küçük bir liste olarak durur.
                            ColumnLayout {
                                visible: taskCard.endedItems.length > 0
                                Layout.fillWidth: true
                                spacing: 4
                                ActionButton {
                                    objectName: "taskEndedToggle_" + (modelData.id || "")
                                    compact: true; quiet: true
                                    glyph: "clock"
                                    text: (taskCard.endedOpen ? "Süresi dolanları gizle" : "Süresi dolan") + " (" + taskCard.endedItems.length + ")"
                                    onClicked: taskCard.endedOpen = !taskCard.endedOpen
                                }
                                Repeater {
                                    model: taskCard.endedOpen ? taskCard.endedItems : []
                                    delegate: RowLayout {
                                        id: endedRow
                                        required property var modelData
                                        Layout.fillWidth: true
                                        Layout.leftMargin: 10
                                        spacing: 10
                                        Text {
                                            Layout.fillWidth: true; Layout.minimumWidth: 0
                                            text: endedRow.modelData.title || "Sonuç"
                                            color: theme.muted; font.pixelSize: 12; elide: Text.ElideRight; textFormat: Text.PlainText
                                        }
                                        Text {
                                            readonly property date when: new Date(endedRow.modelData.ended_at || "")
                                            text: isNaN(when.getTime()) ? "Bitti" : (endedRow.modelData.ended_at_is_observation ? "Ücretli görüldü " : "Bitiş ") + Qt.formatDateTime(when, "dd.MM.yyyy")
                                            color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText
                                        }
                                    }
                                }
                            }

                            // Readable fallback card when there are no structured items (reminders / error / plain text)
                            Rectangle {
                                visible: (taskCard.allResultItems.length === 0 || Boolean(modelData.last_error)) && taskCard.resultText.length > 0
                                Layout.fillWidth: true
                                implicitHeight: plainResTxt.implicitHeight + 18
                                radius: 10
                                color: theme.background
                                border.width: 1
                                border.color: modelData.last_error ? theme.dangerBorder : theme.borderSubtle
                                Text {
                                    id: plainResTxt
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                                    text: taskCard.resultText
                                    color: modelData.last_error ? theme.warning : theme.textSecondary
                                    font.pixelSize: 13; wrapMode: Text.WordWrap
                                    maximumLineCount: taskCard.detailsOpen ? 30 : 3
                                    elide: Text.ElideRight
                                    textFormat: Text.PlainText
                                }
                            }

                            // Action bar + collapsible full details
                            Flow {
                                Layout.fillWidth: true
                                spacing: 8

                                ActionButton {
                                    objectName: "taskRunBtn_" + (modelData.id || "")
                                    compact: true
                                    accentFill: modelData.status === "awaiting_approval"
                                    glyph: modelData.status === "awaiting_approval" ? "check" : "play"
                                    text: modelData.status === "awaiting_approval"
                                        ? "Onayla"
                                        : (modelData.status === "failed" || modelData.status === "cancelled" ? "Yeniden Dene" : "Çalıştır")
                                    onClicked: {
                                        if (modelData.status === "awaiting_approval") backend.automation.approveTask(modelData.id)
                                        else if (modelData.status === "failed" || modelData.status === "cancelled") backend.automation.retryTask(modelData.id)
                                        else backend.automation.runNow(modelData.id)
                                    }
                                }

                                ActionButton {
                                    objectName: "taskEditBtn_" + (modelData.id || "")
                                    compact: true; quiet: true
                                    glyph: "edit"
                                    text: "Düzenle"
                                    onClicked: root.loadTaskIntoForm(modelData)
                                }

                                ActionButton {
                                    objectName: "taskResultToggle_" + (modelData.id || "")
                                    compact: true; quiet: true
                                    visible: taskCard.resultText.length > 0 || taskCard.resultItems.length > 4 || Boolean(modelData.description)
                                    text: taskCard.detailsOpen
                                        ? "Ayrıntıları gizle"
                                        : (taskCard.resultItems.length > 4 ? ("Tüm sonuçlar (" + taskCard.resultItems.length + ")") : "Görev ayrıntıları")
                                    onClicked: taskCard.detailsOpen = !taskCard.detailsOpen
                                }

                                ActionButton {
                                    id: taskMenuBtn
                                    objectName: "taskContextMenuBtn"
                                    compact: true; quiet: true
                                    text: "⋯"
                                    hint: "Diğer işlemler"
                                    onClicked: taskActionsMenu.open()
                                    Menu {
                                        id: taskActionsMenu
                                        y: taskMenuBtn.height + 4
                                        background: Rectangle {
                                            implicitWidth: 168
                                            color: theme.surface; border.color: theme.border; radius: theme.radiusControl
                                        }
                                        MenuItem {
                                            text: "Yeniden Dene"
                                            onTriggered: backend.automation.retryTask(modelData.id)
                                            contentItem: Text { text: parent.text; color: theme.text; font.pixelSize: 12; verticalAlignment: Text.AlignVCenter; leftPadding: 8 }
                                        }
                                        MenuItem {
                                            text: "İptal Et"
                                            onTriggered: backend.automation.cancelTask(modelData.id)
                                            contentItem: Text { text: parent.text; color: theme.warning; font.pixelSize: 12; verticalAlignment: Text.AlignVCenter; leftPadding: 8 }
                                        }
                                        MenuItem {
                                            text: "Sil"
                                            onTriggered: {
                                                root.pendingDeleteTaskId = modelData.id
                                                root.pendingDeleteTaskTitle = modelData.title || "Görev"
                                                deleteTaskDialog.open()
                                            }
                                            contentItem: Text { text: parent.text; color: theme.danger; font.pixelSize: 12; verticalAlignment: Text.AlignVCenter; leftPadding: 8 }
                                        }
                                    }
                                }
                            }

                            // Expandable Task Definition & Full Summary Details
                            Rectangle {
                                visible: taskCard.detailsOpen && Boolean(modelData.description)
                                Layout.fillWidth: true
                                implicitHeight: detCol.implicitHeight + 20
                                radius: 10
                                color: theme.background
                                border.color: modelData.last_error ? theme.dangerBorder : theme.borderSubtle
                                ColumnLayout {
                                    id: detCol
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                    spacing: 6
                                    Text {
                                        visible: Boolean(modelData.description)
                                        Layout.fillWidth: true
                                        text: "Görev tanımı: " + (modelData.description || "")
                                        color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        // ---- TAB 1: ÇALIŞMA GEÇMİŞİ (Dedicated History Tab) ----
        UiScrollView {
            id: runsScroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            visible: root.activeTab === 1

            ColumnLayout {
                width: Math.max(360, runsScroll.availableWidth - 6)
                spacing: 12

                Flow {
                    Layout.fillWidth: true
                    spacing: 8
                    visible: root.runFilter !== "all" || root.failedRunCount > 0 || root.resultRunCount !== root.runGroups.length
                    TabAction { chip: true; text: "Tümü"; selected: root.runFilter === "all"; quiet: !selected; implicitHeight: 30; onClicked: root.runFilter = "all" }
                    TabAction { chip: true; objectName: "automationRunFilterResult"; text: "Yeni sonuç (" + root.resultRunCount + ")"; selected: root.runFilter === "result"; quiet: !selected; implicitHeight: 30; onClicked: root.runFilter = "result" }
                    TabAction {
                        chip: true
                        visible: root.failedRunCount > 0 || root.runFilter === "failed"
                        text: "Başarısız (" + root.failedRunCount + ")"
                        selected: root.runFilter === "failed"; quiet: !selected; implicitHeight: 30
                        onClicked: root.runFilter = "failed"
                    }
                }

                EmptyState {
                    visible: root.filteredRuns.length === 0
                    Layout.fillWidth: true
                    glyph: "clock"
                    text: "Bu filtrede gösterilecek çalışma kaydı bulunmuyor."
                }

                Repeater {
                    model: root.filteredRuns
                    delegate: SurfaceCard {
                        id: runCard
                        property bool technical: false
                        required property var modelData
                        property bool expanded: false
                        readonly property color rTone: root.statusColor(modelData.status)
                        Layout.fillWidth: true
                        implicitHeight: runCol.implicitHeight + 20
                        radius: theme.radiusCard
                        border.color: modelData.status === "failed" ? theme.dangerBorder : theme.border

                        ColumnLayout {
                            id: runCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10; leftMargin: 14; rightMargin: 14 }
                            spacing: 4

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10
                                LineIcon {
                                    width: 17; height: 17
                                    kind: modelData.status === "completed" ? "check" : (modelData.status === "failed" ? "alert" : "clock")
                                    ink: runCard.rTone
                                }
                                Text {
                                    Layout.fillWidth: true; Layout.minimumWidth: 0
                                    text: modelData.task_title || "Görev"
                                    color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                                    elide: Text.ElideRight; textFormat: Text.PlainText
                                }
                                Rectangle {
                                    radius: 8; implicitHeight: 22; implicitWidth: rSt.implicitWidth + 12
                                    color: Qt.rgba(runCard.rTone.r, runCard.rTone.g, runCard.rTone.b, 0.14)
                                    border.color: Qt.rgba(runCard.rTone.r, runCard.rTone.g, runCard.rTone.b, 0.36)
                                    Text { id: rSt; anchors.centerIn: parent; text: root.statusLabel(modelData.status); color: runCard.rTone; font.pixelSize: 12; font.weight: Font.DemiBold }
                                }
                                Text {
                                    text: modelData.count > 1 ? (modelData.count + " kontrol · " + modelData.first_tr + " – " + modelData.started_tr)
                                        : ((modelData.started_tr || "") + " · " + root.formatDuration(modelData.duration_ms))
                                    color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText
                                }
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                visible: Boolean(modelData.summary || modelData.error)
                                spacing: 8
                                Text {
                                    Layout.fillWidth: true
                                    visible: !runCard.expanded
                                    text: modelData.error_plain_tr || modelData.caption || (modelData.cards && modelData.cards.length ? modelData.cards[0].title : modelData.error || "")
                                    color: modelData.error ? theme.warning : theme.textSecondary
                                    font.pixelSize: 12; maximumLineCount: 1; elide: Text.ElideRight; textFormat: Text.PlainText
                                }
                                Item { Layout.fillWidth: true; visible: runCard.expanded }
                                ActionButton {
                                    compact: true; quiet: true; implicitHeight: 26
                                    objectName: "automationRunDetails_" + modelData.run_id
                                    text: runCard.expanded ? "Ayrıntıları gizle" : "Ayrıntılar"
                                    onClicked: runCard.expanded = !runCard.expanded
                                }
                            }

                            Rectangle {
                                visible: runCard.expanded && Boolean(modelData.summary || modelData.error || (Array.isArray(modelData.result_items) && modelData.result_items.length > 0))
                                Layout.fillWidth: true
                                implicitHeight: runDetCol.implicitHeight + 20
                                radius: 10
                                color: theme.background
                                border.color: modelData.error ? theme.dangerBorder : theme.borderSubtle
                                ColumnLayout {
                                    id: runDetCol
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                    spacing: 8
                                    TextEdit {
                                        id: runDetTxt
                                        visible: Boolean(modelData.caption || modelData.error)
                                        Layout.fillWidth: true
                                        readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
                                        textFormat: TextEdit.PlainText
                                        color: modelData.error ? theme.warning : theme.textSecondary
                                        font.pixelSize: 13
                                        text: modelData.error_plain_tr || modelData.caption || (modelData.cards && modelData.cards.length ? modelData.cards[0].title : modelData.error || "")
                                    }
                                    Text {
                                        Layout.fillWidth: true
                                        visible: modelData.count > 1
                                        text: "Kontrol saatleri: " + (modelData.times || []).join(", ")
                                        color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                    SourceGrid { entries: runCard.expanded ? (modelData.cards || modelData.result_items || []) : [] }
                                    ActionButton {
                                        visible: Boolean(modelData.error && modelData.error_plain_tr && modelData.error !== modelData.error_plain_tr)
                                        text: runCard.technical ? "Teknik ayrıntıları gizle" : "Teknik ayrıntılar"
                                        quiet: true
                                        onClicked: runCard.technical = !runCard.technical
                                    }
                                    TextEdit {
                                        visible: runCard.technical && Boolean(modelData.error && modelData.error_plain_tr && modelData.error !== modelData.error_plain_tr)
                                        Layout.fillWidth: true
                                        readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
                                        textFormat: TextEdit.PlainText
                                        color: theme.muted
                                        font.family: "monospace"
                                        font.pixelSize: 12
                                        text: "Teknik ayrıntı: " + String(modelData.error || "")
                                    }
                                }
                            }
                        }
                    }
                }

                RowLayout {
                    readonly property var page: (backend && backend.automation && backend.automation.runPage) || ({})
                    objectName: "automationRunPager"
                    Layout.fillWidth: true
                    spacing: 8
                    visible: Boolean(page.newer || page.older)
                    ActionButton {
                        objectName: "automationRunsNewer"
                        text: "Daha yeni"; compact: true; quiet: true; enabled: Boolean(parent.page.newer)
                        onClicked: { backend.automation.turnRunPage(-1); runsScroll.contentItem.contentY = 0 }
                    }
                    Text {
                        text: parent.page.first + "–" + parent.page.last + " / " + parent.page.total + " çalışma"
                        color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText
                    }
                    ActionButton {
                        objectName: "automationRunsOlder"
                        text: "Daha eski"; compact: true; quiet: true; enabled: Boolean(parent.page.older)
                        onClicked: { backend.automation.turnRunPage(1); runsScroll.contentItem.contentY = 0 }
                    }
                    Item { Layout.fillWidth: true }
                }
            }
        }
    }

    UiDialog {
        id: deleteTaskDialog
        objectName: "deleteTaskConfirmDialog"
        parent: Overlay.overlay
        modal: true
        anchors.centerIn: parent
        width: Math.min(parent ? parent.width - 40 : 420, 420)
        title: "Görevi sil"
        ColumnLayout {
            Layout.fillWidth: true; spacing: 14
            Text {
                Layout.fillWidth: true
                text: "'" + root.pendingDeleteTaskTitle + "' görevini kalıcı olarak silmek istiyor musunuz?"
                color: theme.textSecondary; font.pixelSize: 13; wrapMode: Text.WordWrap; textFormat: Text.PlainText
            }
            RowLayout {
                Layout.fillWidth: true; spacing: 8
                Item { Layout.fillWidth: true }
                ActionButton { text: "Vazgeç"; quiet: true; onClicked: deleteTaskDialog.close() }
                ActionButton {
                    text: "Sil"; primary: true; tone: "danger"
                    onClicked: {
                        if (root.pendingDeleteTaskId) backend.automation.deleteTask(root.pendingDeleteTaskId)
                        root.pendingDeleteTaskId = ""
                        deleteTaskDialog.close()
                    }
                }
            }
        }
    }
}

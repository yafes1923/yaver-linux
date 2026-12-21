import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

SurfaceCard {
    id: panelRoot
    objectName: "proactiveBriefingPanel"

    // Can be embedded directly inside SettingsPage.qml or AutomationPage.qml.
    property bool embedded: false
    // Optional explicit controller override for decoupled testing or host wiring;
    // falls back to `backend` when running inside Yaver Linux.
    property var panelController: null
    readonly property var host: panelController !== null
        ? panelController
        : (typeof backend !== "undefined" && backend !== null ? backend : null)

    // Local/override state maps (also sync smoothly with host properties when present)
    property var briefingPrefs: ({
        enabled: false,
        frequency: "once_daily",
        scheduled_time: "08:30",
        weather: true,
        news: true,
        reminders: true,
        tasks: true,
        system_health: true,
        interrupted_tasks: true,
        security: true,
        updates: true,
        spoken: false,
        notify_desktop: true
    })

    property var proactivePrefs: ({
        enabled: false,
        quiet_hours_enabled: true,
        quiet_hours_start: "23:00",
        quiet_hours_end: "08:00",
        respect_game_mode: true,
        allow_critical_security_in_game_mode: true,
        min_severity: "attention",
        cooldown_minutes: 90,
        daily_non_critical_limit: 4,
        categories: {
            hardware_thermal: true,
            memory_pressure: true,
            recurring_solved_error: true,
            security_updates: true,
            storage_health: true,
            interrupted_tasks: true,
            failed_automations: true,
            automation_opportunity: true,
            useful_lessons: true,
            upcoming_reminders: true,
            game_deferred_jobs: true
        }
    })

    property var proactiveItemsOverride: null
    property string previewTextOverride: ""
    property bool previewBusyOverride: false

    // Signals for host containers (SettingsPage.qml / AutomationPage.qml / controller.py)
    signal briefingToggled(bool enabled)
    signal briefingOptionChanged(string key, var value)
    signal briefingPreviewRequested()
    signal proactiveToggled(bool enabled)
    signal proactiveOptionChanged(string key, var value)
    signal proactiveCategoryChanged(string category, bool enabled)
    signal proactiveCheckRequested()
    signal proactiveItemDismissed(string itemId, string dedupKey)
    signal proactiveItemSnoozed(string itemId, string dedupKey, int minutes)
    signal proactiveItemActionRequested(string actionId, var item)

    Theme { id: theme }

    readonly property var effectiveBriefing: (host !== null && host.briefingPrefs) ? host.briefingPrefs : briefingPrefs
    readonly property var effectiveProactive: (host !== null && host.proactivePrefs) ? host.proactivePrefs : proactivePrefs
    readonly property var effectiveCategories: (effectiveProactive && effectiveProactive.categories)
        ? effectiveProactive.categories
        : ({})
    readonly property var proactiveItems: proactiveItemsOverride !== null
        ? proactiveItemsOverride
        : ((host !== null && host.proactiveItems) ? host.proactiveItems : [])
    readonly property string briefingPreviewText: previewTextOverride.length > 0
        ? previewTextOverride
        : ((host !== null && host.startupBriefingLastText) ? String(host.startupBriefingLastText) : "")
    readonly property bool briefingBusy: previewBusyOverride
        || (host !== null && Boolean(host.startupBriefingBusy))

    readonly property var frequencyCodes: ["once_daily", "morning_and_evening", "every_start"]
    readonly property var frequencyLabels: [
        "Günde bir kez (önerilen)",
        "Sabah ve akşam",
        "Her açılışta"
    ]

    readonly property var severityCodes: ["info", "attention", "high", "critical"]
    readonly property var severityLabels: [
        "Bilgi ve üzeri",
        "Dikkat ve üzeri (önerilen)",
        "Yüksek ve üzeri",
        "Yalnızca kritik"
    ]

    readonly property var categoryDefinitions: [
        { key: "storage_health", label: "Depolama sağlığı ve disk doluluğu" },
        { key: "memory_pressure", label: "Gerçek bellek baskısı (MemAvailable)" },
        { key: "recurring_solved_error", label: "Tekrarlayan çözülmüş hatalar" },
        { key: "security_updates", label: "Doğrulanmış önemli güvenlik güncellemeleri" },
        { key: "failed_automations", label: "Başarısız otomasyon çalıştırmaları" },
        { key: "interrupted_tasks", label: "Yarım kalan önemli görevler" },
        { key: "automation_opportunity", label: "Otomasyona uygun tekrarlı işlemler" },
        { key: "hardware_thermal", label: "Donanım sıcaklığı ve termal eşikler" },
        { key: "upcoming_reminders", label: "Yaklaşan hatırlatmalar (son 2 saat)" },
        { key: "useful_lessons", label: "Öğrenilen faydalı yöntemler (düşük sıklık)" },
        { key: "game_deferred_jobs", label: "Oyun sonrası ertelenen görevler" }
    ]

    color: embedded ? "transparent" : theme.surface
    border.color: embedded ? "transparent" : theme.border
    border.width: embedded ? 0 : 1
    implicitHeight: mainCol.implicitHeight + (embedded ? 0 : 32)

    function _boolVal(obj, key, fallback) {
        if (!obj || typeof obj[key] === "undefined" || obj[key] === null)
            return fallback
        return Boolean(obj[key])
    }

    function _strVal(obj, key, fallback) {
        if (!obj || typeof obj[key] === "undefined" || obj[key] === null)
            return fallback
        var s = String(obj[key]).trim()
        return s.length > 0 ? s : fallback
    }

    function _frequencyIndex(code) {
        var idx = frequencyCodes.indexOf(String(code || "once_daily"))
        return idx >= 0 ? idx : 0
    }

    function _severityIndex(code) {
        var idx = severityCodes.indexOf(String(code || "attention"))
        return idx >= 0 ? idx : 1
    }

    function _badgeTone(sev) {
        if (sev === "critical") return "error"
        if (sev === "high") return "warning"
        if (sev === "attention") return "info"
        return "pending"
    }

    function _severityLabelTr(sev) {
        if (sev === "critical") return "Kritik"
        if (sev === "high") return "Yüksek"
        if (sev === "attention") return "Dikkat"
        return "Bilgi"
    }

    function setBriefingEnabled(val) {
        var next = Object.assign({}, effectiveBriefing)
        next.enabled = Boolean(val)
        briefingPrefs = next
        briefingToggled(Boolean(val))
        if (host !== null && typeof host.setStartupBriefingEnabled === "function") {
            host.setStartupBriefingEnabled(Boolean(val))
        }
    }

    function setBriefingOption(key, val) {
        var next = Object.assign({}, effectiveBriefing)
        next[key] = val
        briefingPrefs = next
        briefingOptionChanged(key, val)
        if (host !== null && typeof host.setStartupBriefingOption === "function") {
            host.setStartupBriefingOption(key, val)
        }
    }

    function setBriefingFrequency(freq) {
        var code = String(freq || "once_daily")
        var next = Object.assign({}, effectiveBriefing)
        next.frequency = code
        briefingPrefs = next
        briefingOptionChanged("frequency", code)
        if (host !== null && typeof host.setStartupBriefingFrequency === "function") {
            host.setStartupBriefingFrequency(code)
        }
    }

    function triggerBriefingPreview() {
        briefingPreviewRequested()
        if (host !== null && typeof host.previewStartupBriefing === "function") {
            host.previewStartupBriefing()
        }
    }

    function setProactiveEnabled(val) {
        var next = Object.assign({}, effectiveProactive)
        next.enabled = Boolean(val)
        proactivePrefs = next
        proactiveToggled(Boolean(val))
        if (host !== null && typeof host.setProactiveEnabled === "function") {
            host.setProactiveEnabled(Boolean(val))
        }
    }

    function setProactiveOption(key, val) {
        var next = Object.assign({}, effectiveProactive)
        next[key] = val
        proactivePrefs = next
        proactiveOptionChanged(key, val)
        if (host !== null && typeof host.setProactiveOption === "function") {
            host.setProactiveOption(key, val)
        }
    }

    function setProactiveCategory(catKey, val) {
        var next = Object.assign({}, effectiveProactive)
        var cats = Object.assign({}, effectiveCategories)
        cats[catKey] = Boolean(val)
        next.categories = cats
        proactivePrefs = next
        proactiveCategoryChanged(catKey, Boolean(val))
        if (host !== null && typeof host.setProactiveCategory === "function") {
            host.setProactiveCategory(catKey, Boolean(val))
        }
    }

    function triggerProactiveCheck() {
        proactiveCheckRequested()
        if (host !== null && typeof host.refreshProactiveSuggestions === "function") {
            host.refreshProactiveSuggestions()
        }
    }

    function inspectItem(item) {
        if (!item) return
        var actionId = String(item.action_id || "")
        proactiveItemActionRequested(actionId, item)
        if (host === null) return
        if (typeof host.openProactiveItem === "function") {
            host.openProactiveItem(actionId)
        } else if (actionId.indexOf("resume_checkpoint:") === 0 && typeof host.resumeTaskCheckpoint === "function") {
            host.resumeTaskCheckpoint(actionId.slice("resume_checkpoint:".length))
        }
    }

    function dismissItem(item) {
        if (!item) return
        var iid = String(item.id || "")
        var dk = String(item.dedup_key || iid)
        proactiveItemDismissed(iid, dk)
        if (host !== null && typeof host.dismissProactiveItem === "function") {
            host.dismissProactiveItem(dk)
        }
    }

    function snoozeItem(item, mins) {
        if (!item) return
        var iid = String(item.id || "")
        var dk = String(item.dedup_key || iid)
        proactiveItemSnoozed(iid, dk, mins)
        if (host !== null && typeof host.snoozeProactiveItem === "function") {
            host.snoozeProactiveItem(dk, mins)
        }
    }

    ColumnLayout {
        id: mainCol
        anchors.left: parent.left
        anchors.right: parent.right
        anchors.top: parent.top
        anchors.margins: panelRoot.embedded ? 0 : 16
        spacing: 14

        // ===== Section 1: Sabah Brifingi ve Akıllı Başlangıç Özeti (Koordineli Tek Bölüm) =====
        SurfaceCard {
            id: briefingCard
            objectName: "morningBriefingSection"
            Layout.fillWidth: true
            color: theme.surfaceAlt
            border.color: theme.borderSubtle
            implicitHeight: briefingCol.implicitHeight + 28

            ColumnLayout {
                id: briefingCol
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: 14
                spacing: 10

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    LineIcon { kind: "bell"; width: 18; height: 18; ink: theme.accent }
                    Text {
                        Layout.fillWidth: true
                        text: "Sabah Brifingi ve Akıllı Başlangıç Özeti"
                        textFormat: Text.PlainText
                        color: theme.text
                        font.pixelSize: 15
                        font.weight: Font.DemiBold
                        wrapMode: Text.WordWrap
                    }
                    StatusBadge {
                        text: panelRoot._boolVal(panelRoot.effectiveBriefing, "enabled", false) ? "Etkin" : "Kapalı"
                        tone: panelRoot._boolVal(panelRoot.effectiveBriefing, "enabled", false) ? "success" : "cancelled"
                    }
                }

                Text {
                    Layout.fillWidth: true
                    text: "Sabah brifingi ve açılış özeti tek koordineli ayarla yönetilir. Varsayılan olarak kapalıdır; yerel saate göre selamlar, sıfır yapay zekâ maliyetiyle kısa ve doğal Türkçe özet hazırlar."
                    textFormat: Text.PlainText
                    color: theme.muted
                    font.pixelSize: theme.fontSmall
                    wrapMode: Text.WordWrap
                }

                UiSwitch {
                    objectName: "briefingEnabledSwitch"
                    text: "Sabah brifingi ve akıllı başlangıç özetini etkinleştir"
                    checked: panelRoot._boolVal(panelRoot.effectiveBriefing, "enabled", false)
                    onToggled: panelRoot.setBriefingEnabled(checked)
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Text {
                        text: "Başlangıç sıklığı"
                        textFormat: Text.PlainText
                        color: theme.textSecondary
                        font.pixelSize: theme.fontSmall
                    }
                    UiCombo {
                        objectName: "briefingFrequencyCombo"
                        label: "Başlangıç sıklığı"
                        Layout.fillWidth: true
                        model: panelRoot.frequencyLabels
                        currentIndex: panelRoot._frequencyIndex(panelRoot._strVal(panelRoot.effectiveBriefing, "frequency", "once_daily"))
                        onActivated: function(idx) {
                            var code = panelRoot.frequencyCodes[idx] || "once_daily"
                            panelRoot.setBriefingFrequency(code)
                        }
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Text {
                        text: "Zamanlanmış sabah saati (SS:DD)"
                        textFormat: Text.PlainText
                        color: theme.textSecondary
                        font.pixelSize: theme.fontSmall
                    }
                    SettingInput {
                        id: briefingTimeInput
                        objectName: "briefingScheduledTimeInput"
                        Layout.preferredWidth: 110
                        text: panelRoot._strVal(panelRoot.effectiveBriefing, "scheduled_time", "08:30")
                        placeholderText: "08:30"
                        maximumLength: 5
                    }
                    ActionButton {
                        objectName: "saveBriefingTimeBtn"
                        text: "Saati Kaydet"
                        compact: true
                        onClicked: panelRoot.setBriefingOption("scheduled_time", briefingTimeInput.text.trim())
                    }
                    Item { Layout.fillWidth: true }
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: width >= 540 ? 2 : 1
                    columnSpacing: 12
                    rowSpacing: 4

                    UiSwitch {
                        objectName: "briefingOptWeather"
                        text: "Hava durumu (doğrulanmış konum)"
                        checked: panelRoot._boolVal(panelRoot.effectiveBriefing, "weather", true)
                        onToggled: panelRoot.setBriefingOption("weather", checked)
                    }
                    UiSwitch {
                        objectName: "briefingOptNews"
                        text: "Doğrulanmış önemli gündem"
                        checked: panelRoot._boolVal(panelRoot.effectiveBriefing, "news", true)
                        onToggled: panelRoot.setBriefingOption("news", checked)
                    }
                    UiSwitch {
                        objectName: "briefingOptReminders"
                        text: "Yaklaşan hatırlatmalar"
                        checked: panelRoot._boolVal(panelRoot.effectiveBriefing, "reminders", true)
                        onToggled: panelRoot.setBriefingOption("reminders", checked)
                    }
                    UiSwitch {
                        objectName: "briefingOptTasks"
                        text: "Yaklaşan zamanlanmış görevler"
                        checked: panelRoot._boolVal(panelRoot.effectiveBriefing, "tasks", true)
                        onToggled: panelRoot.setBriefingOption("tasks", checked)
                    }
                    UiSwitch {
                        objectName: "briefingOptSystemHealth"
                        text: "Sistem durumu (sıcaklık, disk, RAM, açılış)"
                        checked: panelRoot._boolVal(panelRoot.effectiveBriefing, "system_health", true)
                        onToggled: panelRoot.setBriefingOption("system_health", checked)
                    }
                    UiSwitch {
                        objectName: "briefingOptInterrupted"
                        text: "Yarım kalan önemli çalışmalar"
                        checked: panelRoot._boolVal(panelRoot.effectiveBriefing, "interrupted_tasks", true)
                        onToggled: panelRoot.setBriefingOption("interrupted_tasks", checked)
                    }
                    UiSwitch {
                        objectName: "briefingOptSecurity"
                        text: "Doğrulanmış güvenlik duyuruları"
                        checked: panelRoot._boolVal(panelRoot.effectiveBriefing, "security", true)
                        onToggled: panelRoot.setBriefingOption("security", checked)
                    }
                    UiSwitch {
                        objectName: "briefingOptUpdates"
                        text: "Bekleyen güvenlik güncellemeleri"
                        checked: panelRoot._boolVal(panelRoot.effectiveBriefing, "updates", true)
                        onToggled: panelRoot.setBriefingOption("updates", checked)
                    }
                    UiSwitch {
                        objectName: "briefingOptSpoken"
                        text: "Sesli okuma (Yaver sesi)"
                        checked: panelRoot._boolVal(panelRoot.effectiveBriefing, "spoken", false)
                        onToggled: panelRoot.setBriefingOption("spoken", checked)
                    }
                    UiSwitch {
                        objectName: "briefingOptDesktopNotify"
                        text: "Uygulama kapalıyken masaüstü bildirimi"
                        checked: panelRoot._boolVal(panelRoot.effectiveBriefing, "notify_desktop", true)
                        onToggled: panelRoot.setBriefingOption("notify_desktop", checked)
                    }
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    ActionButton {
                        objectName: "briefingPreviewButton"
                        text: panelRoot.briefingBusy ? "Hazırlanıyor..." : "Şimdi Önizle"
                        primary: true
                        enabled: !panelRoot.briefingBusy
                        onClicked: panelRoot.triggerBriefingPreview()
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "Zamanlayıcı (yaver-zamanlayici.timer) ile uyumlu · izinsiz etkinleştirme veya paket kurulumu yapılmaz."
                        textFormat: Text.PlainText
                        color: theme.muted
                        font.pixelSize: 11
                        wrapMode: Text.WordWrap
                    }
                }

                Rectangle {
                    visible: panelRoot.briefingPreviewText.length > 0
                    Layout.fillWidth: true
                    implicitHeight: previewLabel.implicitHeight + 18
                    radius: theme.radiusControl
                    color: theme.surface
                    border.color: theme.borderSubtle
                    border.width: 1

                    Text {
                        id: previewLabel
                        objectName: "briefingPreviewOutput"
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.top: parent.top
                        anchors.margins: 9
                        text: panelRoot.briefingPreviewText
                        textFormat: Text.PlainText
                        color: theme.text
                        font.pixelSize: theme.fontSmall
                        wrapMode: Text.WordWrap
                    }
                }
            }
        }

        // ===== Section 2: Proaktif Kişisel Asistan =====
        SurfaceCard {
            id: proactiveCard
            objectName: "proactiveAssistantSection"
            Layout.fillWidth: true
            color: theme.surfaceAlt
            border.color: theme.borderSubtle
            implicitHeight: proactiveCol.implicitHeight + 28

            ColumnLayout {
                id: proactiveCol
                anchors.left: parent.left
                anchors.right: parent.right
                anchors.top: parent.top
                anchors.margins: 14
                spacing: 10

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    LineIcon { kind: "shield"; width: 18; height: 18; ink: theme.accent }
                    Text {
                        Layout.fillWidth: true
                        text: "Proaktif Kişisel Asistan"
                        textFormat: Text.PlainText
                        color: theme.text
                        font.pixelSize: 15
                        font.weight: Font.DemiBold
                        wrapMode: Text.WordWrap
                    }
                    StatusBadge {
                        text: panelRoot._boolVal(panelRoot.effectiveProactive, "enabled", false) ? "Etkin" : "Kapalı"
                        tone: panelRoot._boolVal(panelRoot.effectiveProactive, "enabled", false) ? "success" : "cancelled"
                    }
                }

                Text {
                    Layout.fillWidth: true
                    text: "Tamamen yerel, sıfır yapay zekâ çağrısıyla sistem, güvenlik, hata ve tekrarlı işlem kontrolleri yapar; günlük kritik olmayan bildirim sınırı uygular, sessiz saatlerde ve oyun sırasında kritik olmayanları erteler."
                    textFormat: Text.PlainText
                    color: theme.muted
                    font.pixelSize: theme.fontSmall
                    wrapMode: Text.WordWrap
                }

                UiSwitch {
                    objectName: "proactiveEnabledSwitch"
                    text: "Proaktif öneri ve uyarıları etkinleştir"
                    checked: panelRoot._boolVal(panelRoot.effectiveProactive, "enabled", false)
                    onToggled: panelRoot.setProactiveEnabled(checked)
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8

                    UiSwitch {
                        objectName: "proactiveQuietHoursSwitch"
                        Layout.fillWidth: false
                        text: "Sessiz saatler"
                        checked: panelRoot._boolVal(panelRoot.effectiveProactive, "quiet_hours_enabled", true)
                        onToggled: panelRoot.setProactiveOption("quiet_hours_enabled", checked)
                    }
                    SettingInput {
                        id: quietStartInput
                        objectName: "proactiveQuietStartInput"
                        Layout.preferredWidth: 88
                        text: panelRoot._strVal(panelRoot.effectiveProactive, "quiet_hours_start", "23:00")
                        placeholderText: "23:00"
                        maximumLength: 5
                    }
                    Text {
                        text: "–"
                        textFormat: Text.PlainText
                        color: theme.textSecondary
                        font.pixelSize: theme.fontBody
                    }
                    SettingInput {
                        id: quietEndInput
                        objectName: "proactiveQuietEndInput"
                        Layout.preferredWidth: 88
                        text: panelRoot._strVal(panelRoot.effectiveProactive, "quiet_hours_end", "08:00")
                        placeholderText: "08:00"
                        maximumLength: 5
                    }
                    ActionButton {
                        objectName: "saveQuietHoursBtn"
                        text: "Kaydet"
                        compact: true
                        onClicked: {
                            panelRoot.setProactiveOption("quiet_hours_start", quietStartInput.text.trim())
                            panelRoot.setProactiveOption("quiet_hours_end", quietEndInput.text.trim())
                        }
                    }
                    Item { Layout.fillWidth: true }
                }

                UiSwitch {
                    objectName: "proactiveGameModeSwitch"
                    text: "Oyun modu koruması (oyun oynarken yalnızca kritik uyarıları göster)"
                    checked: panelRoot._boolVal(panelRoot.effectiveProactive, "respect_game_mode", true)
                    onToggled: panelRoot.setProactiveOption("respect_game_mode", checked)
                }

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Text {
                        text: "En düşük bildirim önemi"
                        textFormat: Text.PlainText
                        color: theme.textSecondary
                        font.pixelSize: theme.fontSmall
                    }
                    UiCombo {
                        objectName: "proactiveMinSeverityCombo"
                        label: "En düşük bildirim önemi"
                        Layout.fillWidth: true
                        model: panelRoot.severityLabels
                        currentIndex: panelRoot._severityIndex(panelRoot._strVal(panelRoot.effectiveProactive, "min_severity", "attention"))
                        onActivated: function(idx) {
                            var code = panelRoot.severityCodes[idx] || "attention"
                            panelRoot.setProactiveOption("min_severity", code)
                        }
                    }
                    ActionButton {
                        objectName: "proactiveCheckNowBtn"
                        text: "Şimdi Denetle"
                        compact: true
                        onClicked: panelRoot.triggerProactiveCheck()
                    }
                }

                Text {
                    Layout.fillWidth: true
                    text: "İzlenecek Kategoriler (Yerel Kontroller)"
                    textFormat: Text.PlainText
                    color: theme.textSecondary
                    font.pixelSize: theme.fontSmall
                    font.weight: Font.DemiBold
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: width >= 540 ? 2 : 1
                    columnSpacing: 12
                    rowSpacing: 4

                    Repeater {
                        model: panelRoot.categoryDefinitions
                        delegate: UiSwitch {
                            required property var modelData
                            objectName: "proactiveCat_" + modelData.key
                            text: modelData.label
                            checked: panelRoot._boolVal(panelRoot.effectiveCategories, modelData.key, true)
                            onToggled: panelRoot.setProactiveCategory(modelData.key, checked)
                        }
                    }
                }

                // ===== Active Proactive Suggestion Cards =====
                Text {
                    Layout.fillWidth: true
                    text: "Anlık Proaktif Öneriler (" + panelRoot.proactiveItems.length + ")"
                    textFormat: Text.PlainText
                    color: theme.textSecondary
                    font.pixelSize: theme.fontSmall
                    font.weight: Font.DemiBold
                }

                Text {
                    visible: panelRoot.proactiveItems.length === 0
                    Layout.fillWidth: true
                    text: "Şu anda dikkat gerektiren proaktif bir öneri yok."
                    textFormat: Text.PlainText
                    color: theme.muted
                    font.pixelSize: theme.fontSmall
                    wrapMode: Text.WordWrap
                }

                Repeater {
                    model: panelRoot.proactiveItems
                    delegate: Rectangle {
                        id: cardItem
                        required property var modelData
                        Layout.fillWidth: true
                        implicitHeight: cardInner.implicitHeight + 20
                        radius: theme.radiusControl
                        color: modelData.severity === "critical" ? theme.dangerBg : theme.surface
                        border.color: modelData.severity === "critical" ? theme.dangerBorder : theme.borderSubtle
                        border.width: 1

                        ColumnLayout {
                            id: cardInner
                            anchors.left: parent.left
                            anchors.right: parent.right
                            anchors.top: parent.top
                            anchors.margins: 10
                            spacing: 6

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                StatusBadge {
                                    Layout.fillWidth: false
                                    text: panelRoot._severityLabelTr(String(cardItem.modelData.severity || "attention"))
                                    tone: panelRoot._badgeTone(String(cardItem.modelData.severity || "attention"))
                                }
                                Text {
                                    Layout.fillWidth: true
                                    text: String(cardItem.modelData.title_tr || "Proaktif öneri")
                                    textFormat: Text.PlainText
                                    color: theme.text
                                    font.pixelSize: theme.fontBody
                                    font.weight: Font.DemiBold
                                    wrapMode: Text.WordWrap
                                }
                            }

                            Text {
                                visible: String(cardItem.modelData.summary_tr || "").length > 0
                                Layout.fillWidth: true
                                text: String(cardItem.modelData.summary_tr || "")
                                textFormat: Text.PlainText
                                color: theme.textSecondary
                                font.pixelSize: theme.fontSmall
                                wrapMode: Text.WordWrap
                            }

                            Text {
                                visible: String(cardItem.modelData.suggested_action_tr || "").length > 0
                                Layout.fillWidth: true
                                text: "Öneri: " + String(cardItem.modelData.suggested_action_tr || "")
                                textFormat: Text.PlainText
                                color: theme.muted
                                font.pixelSize: 11
                                wrapMode: Text.WordWrap
                            }

                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                ActionButton {
                                    objectName: "inspectProactiveBtn"
                                    text: String(cardItem.modelData.action_id || "").startsWith("resume_checkpoint:")
                                        ? "Sürdür" : "İncele"
                                    primary: true
                                    compact: true
                                    onClicked: panelRoot.inspectItem(cardItem.modelData)
                                }
                                ActionButton {
                                    objectName: "snoozeProactiveBtn"
                                    text: "Daha sonra"
                                    compact: true
                                    onClicked: panelRoot.snoozeItem(cardItem.modelData, 120)
                                }
                                ActionButton {
                                    objectName: "dismissProactiveBtn"
                                    text: "Bir daha önerme"
                                    compact: true
                                    quiet: true
                                    onClicked: panelRoot.dismissItem(cardItem.modelData)
                                }
                                Item { Layout.fillWidth: true }
                            }
                        }
                    }
                }
            }
        }
    }
}

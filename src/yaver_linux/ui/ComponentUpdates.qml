import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: updates
    objectName: "componentUpdatesPage"
    property var service
    spacing: 14
    Theme { id: theme }

    function labels(items) {
        return (items || []).join(" ")
    }
    function performanceNote(id, field) {
        const row = service ? service.rows.find(item => item.id === id) : null
        const report = row ? row[field] : null
        return report && report.regressions ? report.regressions.join(" · ") : ""
    }
    function justifiedTradeoff(id) {
        const row = service ? service.rows.find(item => item.id === id) : null
        return !!(row && row.highlights && row.highlights.some(
                      note => note.startsWith("Güvenlik") || note.startsWith("Kritik")))
    }

    property bool onlyUpdates: false
    property bool showSupport: false
    readonly property var everyRow: updates.service ? updates.service.rows : []
    readonly property var allRows: !updates.service ? [] : (updates.showSupport || !updates.service.visibleRows ? updates.everyRow : updates.service.visibleRows)
    readonly property int newCount: updates.allRows.filter(r => updates.hasUpdate(r)).length
    readonly property string lastCheck: {
        var latest = ""
        for (var i = 0; i < updates.allRows.length; i++)
            if ((updates.allRows[i].checked || "") > latest) latest = updates.allRows[i].checked
        return latest ? new Date(latest).toLocaleString(Qt.locale("tr_TR"), "d MMMM yyyy HH:mm") : ""
    }
    function hasUpdate(row) {
        if (Boolean(row.central_managed))
            return Boolean(row.updatable)
        return (String(row.status || "").indexOf("Yeni sürüm") === 0
                || String(row.status || "").indexOf("Zorunlu güvenlik") === 0)
            && ((row.compatibility || ({})).tier !== "blocked_compat")
    }
    function statusColor(row) {
        if (Boolean(row.mandatory) || String(row.status || "").indexOf("Zorunlu güvenlik") === 0) return theme.danger
        if (String(row.status || "").indexOf("Uyumsuz") === 0 || ((row.compatibility || ({})).tier === "blocked_compat")) return theme.warning
        if (updates.hasUpdate(row)) return theme.accent
        if (row.stale || String(row.status || "").indexOf("doğrulanamadı") >= 0 || String(row.status || "").indexOf("eski") >= 0 || String(row.status || "").indexOf("süresi dolmuş") >= 0) return theme.warning
        return theme.muted
    }
    function supportText(row) {
        if (row.central_managed) {
            var src = row.source_label ? ("Kaynak: " + String(row.source_label)) : ""
            var note = row.update_reason_tr ? String(row.update_reason_tr) : ""
            return src && note ? (src + " · " + note) : (src || note)
        }
        if (row.id === "computer-use") return "Yaver ikili yöneticisi · SHA-256 doğrulama, yedek ve geri dönüşle korunur"
        if (row.id === "playwright") return "Yaver sürüm alanı · yalıtılmış tarayıcı doğrulaması, yedek ve geri dönüş var"
        if (row.venv_managed) {
            var compat = row.compatibility || ({})
            var envLabel = row.ownership_kind === "separate_venv" ? "Ayrı ses ortamı" : "Yaver Python paketi"
            if (compat.tier === "blocked_compat" && compat.reason_tr)
                return envLabel + " · " + String(compat.reason_tr)
            var tier = compat.tier_tr ? (" · " + compat.tier_tr) : ""
            return envLabel + " · Bütünlük doğrulaması, yerel yedek ve otomatik geri dönüş" + tier
        }
        if (row.id === "codex" && updates.service && updates.service.codexInstallMethodLabel)
            return updates.service.codexInstallMethodLabel + " · Sürüm ve çalışma testiyle doğrulanır, başarısız olursa geri alınır"
        if (row.update_reason_tr) return String(row.update_reason_tr)
        if (row.ownership_kind === "system_pacman" || row.owner === "pacman")
            return "CachyOS/Arch sistem paketi (pacman) · Arch'ta tek paket (kısmi) güncelleme sistemi bozabileceği için burada güncellenmez; Yazılım Bilgileri → Sistem güncellemesi ile tam sistem güncellemesinin parçası olarak güncellenir"
        if (row.ownership_kind === "external_cli")
            return "Haricî CLI aracı · Sistem paket yöneticisi veya aracın kendi güncelleyicisi üzerinden güncellenir"
        if (row.ownership_kind === "separate_venv")
            return "Ayrı ses sanal ortamı · Ayarlar → Ses bölümünden ortam yolunu doğrulayın"
        return "Haricî veya bağlı bileşen · Yalnız sürüm bilgisi gösterilir"
    }
    readonly property int systemUpdateCount: updates.allRows.filter(
        r => (r.ownership_kind === "system_pacman" || r.owner === "pacman") && updates.hasUpdate(r)
    ).length

    // 1. Genel güncelleme durumu
    SurfaceCard {
        Layout.fillWidth: true
        implicitHeight: overview.implicitHeight + 24
        ColumnLayout {
            id: overview
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
            spacing: 6
            RowLayout {
                Layout.fillWidth: true
                spacing: 10
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Text {
                        objectName: "componentUpdateSummary"
                        Layout.fillWidth: true
                        text: updates.allRows.length + " bileşen · " + (updates.newCount > 0 ? updates.newCount + " bileşende yeni sürüm var" : "Bilinen yeni sürüm yok")
                        color: updates.newCount > 0 ? theme.accent : theme.text; font.pixelSize: 15; font.weight: Font.DemiBold; wrapMode: Text.WordWrap
                    }
                    Text {
                        Layout.fillWidth: true
                        text: (updates.lastCheck ? "Son kontrol: " + updates.lastCheck : "Henüz kontrol edilmedi")
                            + " · Kontroller yalnız sürüm kaynaklarını sorgular, yapay zekâ kotası kullanmaz."
                        color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                    }
                }
                ActionButton {
                    objectName: "bulkUpdateComponents"
                    text: {
                        var n = updates.service ? updates.service.totalUpdatableCount : 0
                        return n > 0 ? ("Tümünü güncelle ve doğrula (" + n + ")") : "Tümünü güncelle ve doğrula"
                    }
                    primary: true
                    visible: updates.service && updates.service.managedActions
                    enabled: visible && !updates.service.busy && (updates.service.totalUpdatableCount > 0)
                    onClicked: updates.service.updateAllAndVerify()
                }
                ActionButton {
                    objectName: "checkComponentUpdates"
                    text: updates.service && updates.service.busy ? "Kontrol ediliyor…" : "Güncellemeleri kontrol et"
                    primary: !(updates.service && updates.service.managedActions && updates.service.totalUpdatableCount > 0)
                    enabled: updates.service && !updates.service.busy
                    onClicked: updates.service.check()
                }
            }
            Text {
                Layout.fillWidth: true
                visible: text.length > 0
                text: updates.service ? updates.service.message : ""
                color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
            }
            ColumnLayout {
                objectName: "componentBulkProgress"
                Layout.fillWidth: true
                spacing: 4
                visible: updates.service && updates.service.progressItems && updates.service.progressItems.length > 0
                Repeater {
                    model: updates.service ? updates.service.progressItems : []
                    delegate: RowLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        spacing: 8
                        Text {
                            text: modelData.state === "ok" ? "✓" : modelData.state === "failed" ? "!" : modelData.state === "running" ? "…" : "•"
                            color: modelData.state === "ok" ? theme.success : modelData.state === "failed" ? theme.danger : theme.accent
                            font.pixelSize: 12; font.weight: Font.Bold
                        }
                        Text {
                            text: String(modelData.label || "")
                            color: theme.text; font.pixelSize: 12; font.weight: Font.Medium
                        }
                        Text {
                            Layout.fillWidth: true
                            text: String(modelData.detail || "")
                            color: theme.muted; font.pixelSize: 12; elide: Text.ElideRight
                        }
                    }
                }
            }
            Notice {
                objectName: "componentGpgNotice"
                Layout.fillWidth: true
                visible: Boolean(updates.service && updates.service.gpgKeyHealth && updates.service.gpgKeyHealth.warning_tr)
                tone: (updates.service && updates.service.gpgKeyHealth && (updates.service.gpgKeyHealth.status === "expired" || updates.service.gpgKeyHealth.status === "revoked")) ? "danger" : "warning"
                text: updates.service && updates.service.gpgKeyHealth ? String(updates.service.gpgKeyHealth.warning_tr || "") : ""
            }
            Notice {
                objectName: "componentRestartNotice"
                Layout.fillWidth: true
                visible: updates.service && updates.service.restartRequiredComponents && updates.service.restartRequiredComponents.length > 0
                tone: "warning"
                text: "Yeniden başlatma gerekli: " + (updates.service ? updates.service.restartRequiredComponents.join(", ") : "")
                    + " bileşenleri şu an çalışan oturumda yüklüydü. Yeni sürümlerin etkinleşmesi için Yaver'i yeniden başlatın."
            }
        }
    }

    // 2. Kurulu bileşenler
    RowLayout {
        Layout.fillWidth: true
        Text { Layout.fillWidth: true; color: theme.text; font.pixelSize: 18; font.weight: Font.DemiBold; text: "Kurulu bileşenler" }
        ActionButton {
            objectName: "componentShowSupport"
            visible: updates.showSupport || updates.everyRow.length > updates.allRows.length
            compact: true; quiet: true
            text: updates.showSupport ? "Destek parçalarını gizle" : "Destek parçaları (" + (updates.everyRow.length - updates.allRows.length) + ")"
            hint: "Sistemle veya bağlı olduğu bileşenle birlikte güncellenen parçalar"
            onClicked: updates.showSupport = !updates.showSupport
        }
        UiSwitch {
            objectName: "componentOnlyUpdates"
            Layout.fillWidth: false
            text: "Yalnız yeni sürümü olanlar"
            checked: updates.onlyUpdates
            onToggled: updates.onlyUpdates = checked
        }
    }

    Repeater {
        model: updates.onlyUpdates ? updates.allRows.filter(r => updates.hasUpdate(r)) : updates.allRows
        delegate: SurfaceCard {
            id: component
            required property var modelData
            property bool open: false
            readonly property bool isComputerUse: modelData.id === "computer-use"
            readonly property bool isBrowser: modelData.id === "playwright"
            objectName: "component_" + modelData.id
            Layout.fillWidth: true
            implicitHeight: stack.implicitHeight + 18
            ColumnLayout {
                id: stack
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                spacing: 4
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    Text {
                        Layout.preferredWidth: Math.min(175, component.width * 0.24)
                        text: component.modelData.label || ""
                        color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; elide: Text.ElideRight
                    }
                    Text {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 110
                        readonly property string current: component.modelData.installed || "—"
                        readonly property string latest: component.modelData.available || ""
                        text: (current === "Kurulu değil" ? current : "Kurulu " + current) + (latest === "" || latest.replace(/^v/, "") === current.replace(/^v/, "") ? ""
                              : "  →  " + (component.modelData.stale ? "son görülen " : "") + latest)
                        color: theme.textSecondary; font.pixelSize: 12; elide: Text.ElideRight; textFormat: Text.PlainText
                    }
                    Text {
                        objectName: "componentStatus_" + component.modelData.id
                        Layout.maximumWidth: component.width * 0.28
                        text: component.modelData.status || ""
                        color: updates.statusColor(component.modelData); font.pixelSize: 12; elide: Text.ElideRight; textFormat: Text.PlainText
                    }
                    ActionButton {
                        objectName: "updateCentral_" + component.modelData.id
                        compact: true; primary: true
                        text: Boolean(component.modelData.mandatory) ? "Zorunlu güncelle" : "Güncelle"
                        visible: Boolean(component.modelData.central_managed)
                            && Boolean(component.modelData.updatable)
                            && updates.service && updates.service.managedActions
                        enabled: visible && !updates.service.busy
                        onClicked: updates.service.updateComponent(component.modelData.id)
                    }
                    ActionButton {
                        objectName: "rollbackCentral_" + component.modelData.id
                        compact: true; quiet: true
                        text: "Önceki sürüme dön"
                        visible: component.modelData.id === "yaver-app"
                            && Boolean(component.modelData.has_backup)
                            && updates.service && updates.service.managedActions
                        enabled: visible && !updates.service.busy
                        onClicked: updates.service.rollbackComponent(component.modelData.id)
                    }
                    ActionButton {
                        objectName: "updateVenv_" + component.modelData.id
                        compact: true; primary: true
                        text: "Güncelle"
                        visible: !component.isComputerUse && !component.isBrowser && Boolean(component.modelData.venv_managed)
                            && updates.service && updates.service.managedActions
                            && Boolean((component.modelData.compatibility || ({})).eligible)
                        enabled: visible && !updates.service.busy
                        onClicked: updates.service.updateComponent(component.modelData.id)
                    }
                    ActionButton {
                        objectName: "updateCodexButton"
                        compact: true; primary: true
                        text: "Güncelle"
                        visible: component.modelData.id === "codex" && updates.service && updates.service.managedActions
                            && updates.service.codexCandidateReady
                        enabled: visible && !updates.service.busy
                        onClicked: updates.service.updateCodex()
                    }
                    ActionButton {
                        objectName: "rollbackVenv_" + component.modelData.id
                        compact: true; quiet: true
                        text: "Önceki sürüme dön"
                        visible: !component.isComputerUse && !component.isBrowser && Boolean(component.modelData.venv_managed)
                            && updates.service && updates.service.managedActions
                            && Boolean(component.modelData.has_backup)
                        enabled: visible && !updates.service.busy
                        onClicked: updates.service.rollbackComponent(component.modelData.id)
                    }
                    ActionButton {
                        compact: true; quiet: true
                        text: component.open ? "Gizle" : "Ayrıntılar"
                        onClicked: component.open = !component.open
                    }
                }
                Text {
                    objectName: "componentPurpose_" + component.modelData.id
                    Layout.fillWidth: true
                    visible: Boolean(component.modelData.purpose)
                    text: String(component.modelData.purpose || "")
                    color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                }
                Text {
                    Layout.fillWidth: true
                    // Technical ownership/support text only when expanded, or when it carries a compatibility warning.
                    visible: component.open || ((component.modelData.compatibility || ({})).tier === "blocked_compat")
                    text: updates.supportText(component.modelData)
                        + (component.modelData.checked ? " · Son kontrol " + new Date(component.modelData.checked).toLocaleString(Qt.locale("tr_TR"), "d MMM HH:mm") : "")
                    color: ((component.modelData.compatibility || ({})).tier === "blocked_compat") ? theme.warning : theme.subtle
                    font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                }
                Text {
                    objectName: "updateExplanation_" + component.modelData.id
                    Layout.fillWidth: true
                    visible: text.length > 0
                    wrapMode: Text.Wrap
                    textFormat: Text.PlainText
                    color: theme.textSecondary
                    font.pixelSize: 13
                    text: {
                        if (!updates.service || !updates.hasUpdate(component.modelData)) return ""
                        if (component.isBrowser)
                            return updates.service.browserCandidateReady ? (updates.service.browserPairNote || "")
                                                                         : (updates.service.browserUpdateReason || "")
                        if (!updates.service.managedActions) return "Bu profilde yalnızca sürümleri kontrol edebilirsiniz."
                        if (component.isComputerUse) {
                            if (!updates.service.candidateReady) return "Kurulu sürüm veya yeni dosyanın SHA-256 özeti doğrulanamadı. Sürümleri yeniden kontrol edin."
                        }
                        if (!component.modelData.managed && !component.open) return updates.supportText(component.modelData)
                        return ""
                    }
                }
                Flow {
                    Layout.fillWidth: true
                    visible: component.isComputerUse && updates.service && updates.service.managedActions
                    spacing: 8
                    ActionButton {
                        objectName: "installFirstComponent"
                        compact: true; primary: true
                        visible: updates.service && updates.service.firstInstallReady
                        text: "Kur ve doğrula"
                        hint: "Yaver'in incelediği resmî sürümü indirir (yaklaşık 15 MB) ve SHA-256 özetini denetler"
                        enabled: visible && !updates.service.busy
                        onClicked: updates.service.installFirst()
                    }
                    ActionButton {
                        objectName: "compareComponentUpdates"
                        compact: true
                        text: "Sürümleri karşılaştır"
                        enabled: updates.service && updates.service.candidateReady && !updates.service.busy
                        onClicked: updates.service.compare()
                    }
                    ActionButton {
                        objectName: "installComponentUpdate"
                        compact: true
                        text: "Güncelle ve doğrula"
                        enabled: updates.service && updates.service.candidateReady && !updates.service.busy
                        onClicked: { verify.action = "install"; verify.open() }
                    }
                    ActionButton {
                        objectName: "restoreComponentUpdate"
                        compact: true; quiet: true
                        text: "Önceki sürüme dön"
                        enabled: updates.service && updates.service.backups.length > 0 && !updates.service.busy
                        onClicked: { verify.action = "restore"; verify.open() }
                    }
                }
                Flow {
                    Layout.fillWidth: true
                    visible: component.isBrowser && updates.service && (updates.hasUpdate(component.modelData) || updates.service.browserCanRestore)
                    spacing: 8
                    ActionButton {
                        compact: true
                        text: "Sürümleri karşılaştır"
                        visible: updates.service && updates.service.browserCandidateReady
                        enabled: visible && !updates.service.busy
                        onClicked: updates.service.compareBrowser()
                    }
                    ActionButton {
                        compact: true
                        objectName: "installBrowserUpdate"
                        text: "Playwright ve Chromium’u güncelle"
                        visible: updates.hasUpdate(component.modelData)
                        enabled: visible && updates.service && updates.service.browserCandidateReady && !updates.service.busy
                        onClicked: { browserVerify.restore = false; browserVerify.open() }
                    }
                    ActionButton {
                        compact: true; quiet: true
                        text: "Önceki sürüme dön"
                        visible: updates.service && updates.service.browserCanRestore
                        enabled: visible && !updates.service.busy
                        onClicked: { browserVerify.restore = true; browserVerify.open() }
                    }
                }
                // Venv update/rollback buttons are rendered directly in the header row for immediate access.
                ColumnLayout {
                    Layout.fillWidth: true
                    visible: component.open
                    spacing: 4
                    Text {
                        Layout.fillWidth: true
                        text: (component.modelData.purpose || "") + (component.modelData.owner ? " · " + component.modelData.owner : "")
                            + (component.modelData.date ? " · Yayın: " + component.modelData.date : "")
                        color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                    Text {
                        Layout.fillWidth: true
                        visible: !!component.modelData.dependencies
                        text: "Bağımlılıklar: " + (component.modelData.dependencies || "")
                        color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                    Text {
                        Layout.fillWidth: true
                        visible: text.length > 0
                        text: component.modelData.highlights && component.modelData.highlights.length
                              ? "Yayımlayanın notları: " + updates.labels(component.modelData.highlights) : ""
                        color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                    Text {
                        Layout.fillWidth: true
                        visible: text.length > 0
                        color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        text: {
                            const r = component.modelData.comparison
                            return r ? "Yerel ölçüm " + r.old + " → " + r.new + ": " + r.before.ms + " → " + r.after.ms + " ms · CPU "
                                       + r.before.cpu_ms + " → " + r.after.cpu_ms + " ms · PSS " + r.before.pss_mib + " → " + r.after.pss_mib
                                       + " MiB. " + r.scope + ". " + r.quality
                                       + ((r.regressions || []).length ? "\nGerileme: " + r.regressions.join(" · ") : "") : ""
                        }
                    }
                    Text {
                        Layout.fillWidth: true
                        visible: !!component.modelData.browserComparison
                        color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        text: {
                            const r = component.modelData.browserComparison
                            return r ? "Yerel tarayıcı ölçümü " + r.old + " → " + r.new + ": " + r.before.ms + " → " + r.after.ms + " ms"
                                       + (r.before.cpu_ms !== undefined ? " · CPU " + r.before.cpu_ms + " → " + r.after.cpu_ms + " ms" : "")
                                       + (r.before.pss_mib !== undefined ? " · PSS " + r.before.pss_mib + " → " + r.after.pss_mib + " MiB" : "")
                                       + ((r.missing_metrics || []).length ? "\nÖlçülemedi: " + r.missing_metrics.join(", ") : "")
                                       + ((r.regressions || []).length ? "\nGerileme: " + r.regressions.join(" · ") : "") : ""
                        }
                    }
                    Text {
                        Layout.fillWidth: true
                        visible: component.isComputerUse && !!updates.service
                        text: {
                            if (!updates.service || !component.isComputerUse) return ""
                            const last = updates.service.history.find(item => item.outcome === "Güncellendi")
                            return (last ? "Son başarılı güncelleme " + new Date(last.time).toLocaleString(Qt.locale("tr_TR")) + " · " : "")
                                   + updates.service.backups.length + " sürüm yedeği"
                        }
                        color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                    }
                    ActionButton {
                        objectName: "componentReleaseNotes_" + component.modelData.id
                        visible: !!component.modelData.url
                        compact: true; quiet: true
                        text: "Sürüm notlarını aç"
                        onClicked: Qt.openUrlExternally(component.modelData.url)
                    }
                }
            }
        }
    }

    // 3. Güncelleme tercihleri
    CollapsibleCard {
        Layout.fillWidth: true
        title: "Güncelleme tercihleri"
        subtitle: "Otomatik güncelleme varsayılan olarak kapalıdır; açıkça seçtiğiniz tercihler korunur."
        glyph: "settings"
        toggleObjectName: "componentPoliciesToggle"
        GridLayout {
            Layout.fillWidth: true
            columns: updates.width > 640 ? 2 : 1
            columnSpacing: 18
            rowSpacing: 2
            Repeater {
                model: [
                    { key: "discovery", label: "Günlük sürüm kontrolü" },
                    { key: "comparison", label: "Yeni sürümü yerelde karşılaştırmalı test et" },
                    { key: "automatic", label: "Otomatik güncelle (yalnız Yaver'in yönettiği bileşenler)" },
                    { key: "rollback", label: "Sorun olursa otomatik geri dön" },
                    { key: "notifications", label: "Önemli güncellemelerde bildirim" },
                    { key: "prerelease", label: "Ön sürümleri dahil et" }
                ]
                delegate: UiSwitch {
                    required property var modelData
                    objectName: "componentPolicy_" + modelData.key
                    text: modelData.label
                    checked: updates.service ? !!updates.service.policies[modelData.key] : false
                    enabled: updates.service && !updates.service.busy &&
                             (modelData.key !== "automatic" || updates.service.managedActions)
                    onToggled: updates.service.setPolicy(modelData.key, checked)
                }
            }
        }
    }

    // 4. Güncelleme geçmişi
    CollapsibleCard {
        Layout.fillWidth: true
        visible: updates.service && updates.service.history.length > 0
        title: "Güncelleme ve geri dönüş geçmişi (" + (updates.service ? updates.service.history.length : 0) + ")"
        glyph: "clock"
        toggleObjectName: "componentHistoryToggle"
        Repeater {
            model: updates.service ? updates.service.history.slice(0, 12) : []
            delegate: Text {
                required property var modelData
                Layout.fillWidth: true
                color: theme.textSecondary; font.pixelSize: 12
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                text: new Date(modelData.time).toLocaleString(Qt.locale("tr_TR")) +
                      " · " + (modelData.component || "Computer Use") + " · " +
                      modelData.old + " → " + modelData.new + " · " + modelData.outcome
            }
        }
    }

    // 5. Yedekler ve geri yükleme
    SurfaceCard {
        Layout.fillWidth: true
        implicitHeight: backupRow.implicitHeight + 22
        RowLayout {
            id: backupRow
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 11 }
            spacing: 10
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                Text { text: "Yedekler ve geri yükleme"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                Text {
                    Layout.fillWidth: true
                    text: "Computer Use: " + (updates.service ? updates.service.backups.length : 0) + " ikili yedeği (en fazla "
                          + (updates.service ? (updates.service.policies.retention || 3) : 3) + ") · "
                          + "Yaver .venv paketleri: " + (updates.service && updates.service.venvBackups ? updates.service.venvBackups.length : 0) + " yerel tekerlek yedeği · "
                          + "Playwright: " + (updates.service && updates.service.browserBackup && updates.service.browserBackup.version ? ("1 sürüm yedeği (" + updates.service.browserBackup.version + ")") : "güncelleme sonrası oluşur")
                          + ". Sistem (pacman) ve haricî CLI araçları için Yaver yedek tutmaz."
                    color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                }
            }
            ActionButton {
                objectName: "manageComponentBackups"
                text: "Yedekleri yönet"
                onClicked: backupsDialog.open()
            }
        }
    }

    UiDialog {
        id: browserVerify
        parent: Overlay.overlay
        anchors.centerIn: parent
        property bool restore: false
        hasActions: true
        confirmText: restore ? "Playwright geri dönüşünü onayla" : "Playwright güncellemesini onayla"
        title: "Playwright sürüm değişikliği"
        onOpened: browserPerformance.checked = false
        onAccepted: updates.service.switchBrowser(restore, !restore && browserPerformance.checked)
        ColumnLayout {
            width: parent.width
            Text {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: theme.text
                text: "Tarayıcı boşta olmalı. Playwright sürümü mevcut Chromium ile doğrulanacak. Python ortamı ve tarayıcı profilleri korunur."
            }
            CheckBox {
                id: browserPerformance
                visible: !browserVerify.restore && updates.justifiedTradeoff("playwright") &&
                         !!updates.performanceNote("playwright", "browserComparison")
                text: "Yayımlanan düzeltme için performans gerilemesini kabul et"
                Accessible.description: updates.performanceNote("playwright", "browserComparison")
            }
        }
    }

    UiDialog {
        id: verify
        parent: Overlay.overlay
        anchors.centerIn: parent
        objectName: "componentUpdateConfirmation"
        property string action
        hasActions: true
        confirmText: action === "install" ? "Güncellemeyi onayla" : "Geri dönüşü onayla"
        title: action === "install" ? "Computer Use güncellemesi" : "Computer Use geri dönüşü"
        onOpened: computerPerformance.checked = false
        onAccepted: action === "install"
                    ? updates.service.install(computerPerformance.checked)
                    : updates.service.restore()
        ColumnLayout {
            anchors.fill: parent
            Text {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                color: theme.text
                text: verify.action === "install"
                      ? "Computer Use Linux için sürümlü yedek doğrulanacak. Yeni ikili, uygulama boşta ve testler başarılıysa etkinleştirilecek."
                      : "Doğrulanmış önceki Computer Use ikilisi boşta etkinleştirilecek. Ayarlar ve konuşmalar korunur."
            }
            CheckBox {
                id: computerPerformance
                visible: verify.action === "install" && updates.justifiedTradeoff("computer-use") &&
                         !!updates.performanceNote("computer-use", "comparison")
                text: "Yayımlanan düzeltme için performans gerilemesini kabul et"
                Accessible.description: updates.performanceNote("computer-use", "comparison")
            }
        }
    }

    UiDialog {
        id: backupsDialog
        parent: Overlay.overlay
        anchors.centerIn: parent
        objectName: "componentBackupDialog"
        title: "Bileşen yedekleri"
        ColumnLayout {
            anchors.fill: parent
            spacing: 8
            Text {
                Layout.fillWidth: true
                color: theme.text
                wrapMode: Text.WordWrap
                text: {
                    const b = updates.service ? updates.service.backups : []
                    const vb = updates.service && updates.service.venvBackups ? updates.service.venvBackups : []
                    const bytes = b.reduce((sum, row) => sum + row.size, 0) + vb.reduce((sum, row) => sum + row.size, 0)
                    return "Computer Use: " + b.length + " · .venv paketi: " + vb.length
                           + " doğrulanabilir yedek · " + (bytes / 1048576).toFixed(2) + " MiB"
                }
            }
            Repeater {
                model: updates.service ? updates.service.backups.slice(0, 12) : []
                delegate: Text {
                    required property var modelData
                    Layout.fillWidth: true
                    color: theme.muted
                    wrapMode: Text.WordWrap
                    text: modelData.version + " · " + new Date(modelData.created).toLocaleString(Qt.locale("tr_TR"))
                }
            }
            Text {
                readonly property var backup: updates.service ? updates.service.browserBackup : ({})
                Layout.fillWidth: true
                visible: !!backup.version
                color: theme.muted
                text: visible ? "Playwright " + backup.version + " · " +
                                (backup.size / 1048576).toFixed(1) + " MiB · Önceki sürüm" : ""
            }
            Text {
                Layout.fillWidth: true
                visible: updates.service && updates.service.venvBackups && updates.service.venvBackups.length > 0
                color: theme.text
                font.weight: Font.DemiBold
                text: "Yaver yerel paket yedekleri (" + (updates.service && updates.service.venvBackups ? updates.service.venvBackups.length : 0) + ")"
            }
            Repeater {
                model: updates.service && updates.service.venvBackups ? updates.service.venvBackups.slice(0, 12) : []
                delegate: Text {
                    required property var modelData
                    Layout.fillWidth: true
                    color: theme.muted
                    wrapMode: Text.WordWrap
                    text: modelData.label + " (" + modelData.old + " → " + modelData.new + ") · "
                          + (modelData.size / 1048576).toFixed(2) + " MiB · "
                          + (modelData.created ? new Date(modelData.created).toLocaleString(Qt.locale("tr_TR")) : "")
                }
            }
            RowLayout {
                Text { text: "Saklanacak yedek sayısı"; color: theme.text }
                SpinBox {
                    objectName: "componentBackupRetention"
                    from: 1
                    to: 12
                    value: updates.service ? updates.service.policies.retention : 3
                    onValueModified: updates.service.setRetention(value)
                }
            }
            ActionButton {
                text: "Saklama ilkesini uygula"
                enabled: updates.service && updates.service.managedActions && !updates.service.busy
                onClicked: updates.service.prune()
            }
        }
    }
}

import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

// Part of HealthSecurityPage; "root" and "theme" are that page's.
UiScrollView {
    id: ovScroll
    ColumnLayout {
        width: ovScroll.availableWidth - 4
        spacing: 14

        Notice {
            Layout.fillWidth: true
            visible: !backend.automation.guardianEnabled
            tone: "warning"
            text: "İzleme kapalı. Durum yalnız elle başlattığınız taramalarda güncellenir; Ayarlar sekmesinden yeniden açabilirsiniz."
        }

        // ---- GUARDIAN-STANDARD HEALTH HERO STATUS CARD (Health Overview Tab) ----
        SurfaceCard {
            id: healthHeroCard
            objectName: "healthStatusCard"
            visible: root.scope !== "security"
            Layout.fillWidth: true
            implicitHeight: healthHeroCol.implicitHeight + 40
            radius: theme.radiusCard
            color: theme.surface
            readonly property color statusTone: root.healthHeroColor()
            border.width: 1
            border.color: root.domainBlock.state === "critical"
                ? theme.dangerBorder
                : (root.domainBlock.state === "attention" ? theme.warning : theme.border)

            ColumnLayout {
                id: healthHeroCol
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 20 }
                spacing: 16

                // 1. Top-left: status icon, health status title, and truthful coverage description
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 14

                    Rectangle {
                        width: 52; height: 52; radius: 15
                        Layout.alignment: Qt.AlignTop
                        color: Qt.rgba(healthHeroCard.statusTone.r, healthHeroCard.statusTone.g, healthHeroCard.statusTone.b, 0.14)
                        border.width: 1.5
                        border.color: Qt.rgba(healthHeroCard.statusTone.r, healthHeroCard.statusTone.g, healthHeroCard.statusTone.b, 0.45)
                        LineIcon {
                            anchors.centerIn: parent
                            width: 26; height: 26
                            kind: root.heroIconKind()
                            ink: healthHeroCard.statusTone
                        }
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Text {
                            objectName: "healthHeroTitle"
                            Layout.fillWidth: true
                            text: root.heroTitle()
                            color: theme.text; font.pixelSize: 22; font.weight: Font.DemiBold
                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                        Text {
                            objectName: "healthHeroSubtitle"
                            Layout.fillWidth: true
                            text: root.healthHeroDescription()
                            color: theme.textSecondary; font.pixelSize: 13
                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                    }
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: width >= 680 ? 5 : 3
                    columnSpacing: 12
                    rowSpacing: 12
                    Repeater {
                        model: ["İşlemci", "Ekran kartı", "Bellek", "İşlemci sıcaklığı", "Disk doluluğu"]
                        delegate: ColumnLayout {
                            required property int index
                            required property string modelData
                            readonly property var metrics: backend.metrics || ({})
                            readonly property var reading: [metrics.cpu, (metrics.gpu || {}).usage,
                                metrics.ram, metrics.cpuTemp, metrics.disk][index]
                            id: healthReading
                            Layout.fillWidth: true
                            Layout.preferredWidth: 120
                            spacing: 4
                            Text {
                                Layout.fillWidth: true
                                text: healthReading.modelData
                                color: theme.textSecondary; font.pixelSize: 12
                                wrapMode: Text.WordWrap
                            }
                            Text {
                                Layout.fillWidth: true
                                text: typeof healthReading.reading !== "number" || !isFinite(healthReading.reading) || healthReading.reading < 0
                                    ? "—" : healthReading.index === 3 ? Math.round(healthReading.reading) + " °C" : "%" + Math.round(healthReading.reading)
                                color: theme.text; font.pixelSize: 18; font.weight: Font.DemiBold
                            }
                        }
                    }
                }

                // 2. Thin horizontal divider line
                Rectangle {
                    Layout.fillWidth: true
                    height: 1
                    color: theme.border
                }

                // 3. Automatic monitoring toggle row (synced with İzleme Ayarları)
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 14

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 3
                        Text {
                            Layout.fillWidth: true
                            text: "Otomatik sağlık izleme"
                            color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold
                            textFormat: Text.PlainText
                        }
                        Text {
                            objectName: "healthOverviewMonitorSubtitle"
                            Layout.fillWidth: true
                            text: backend.automation.guardianEnabled
                                ? "Açık · Donanım sıcaklığı, disk sağlığı ve sistem servisleri 5 dakikada bir denetleniyor."
                                : "Kapalı · Yalnız elle başlattığınız sağlık taramaları çalışır."
                            color: theme.muted; font.pixelSize: 12
                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                    }

                    PillSwitch {
                        objectName: "healthOverviewMonitorSwitch"
                        checked: backend.automation.guardianEnabled
                        Accessible.name: "Otomatik sağlık izleme"
                        Accessible.description: checked ? "Açık. Kapatmak için tıklayın." : "Kapalı. Açmak için tıklayın."
                        onToggled: backend.automation.setGuardianEnabled(checked)
                    }
                }

                // 4. Equal-width action row: Sağlık Taraması + Ölçüm Kapsamı
                GridLayout {
                    Layout.fillWidth: true
                    columns: healthHeroCard.width >= 460 ? 2 : 1
                    columnSpacing: 12
                    rowSpacing: 10

                    ActionButton {
                        objectName: "guardianHealthScanButton"
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        implicitHeight: 44
                        accentFill: true
                        glyph: "pulse"
                        enabled: !backend.automation.busy
                        text: backend.automation.busy ? "Taranıyor…" : "Sağlık Taraması"
                        onClicked: backend.automation.runGuardianScan()
                    }

                    ActionButton {
                        objectName: "healthCoverageShortcutBtn"
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        implicitHeight: 44
                        glyph: "layers"
                        text: root.domainCoverage.length > 0
                            ? ("Ölçüm Kapsamı (" + root.domainMeasured + "/" + root.domainCoverage.length + ")")
                            : "Ölçüm Kapsamı"
                        onClicked: {
                            root.historyFilter = "coverage"
                            root.tab = 4
                        }
                    }
                }

                // 5. Bottom timestamp
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 6
                    LineIcon { width: 14; height: 14; kind: "clock"; ink: theme.muted }
                    Text {
                        objectName: "healthLastScanText"
                        Layout.fillWidth: true
                        text: root.scan.live_updated_tr
                            ? ("Son canlı güncelleme: " + root.scan.live_updated_tr + (root.scan.scanned_at_tr ? " · Son tam tarama: " + root.scan.scanned_at_tr : ""))
                            : (root.scanned ? ("Son sağlık taraması: " + (root.scan.scanned_at_tr || "—")) : "Son sağlık taraması: Bekleniyor")
                        color: theme.muted; font.pixelSize: 12
                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                }
            }
        }

        CollapsibleCard {
            id: yaverResources
            objectName: "yaverResourcePanel"
            toggleObjectName: "toggleYaverResourcePanel"
            Layout.fillWidth: true
            visible: root.scope === "health"
            glyph: "chip"
            title: "Yaver’in kaynak kullanımı"
            expanded: false
            subtitle: snapshot.measured_at ? memoryText(snapshot.total) : ""
            readonly property var snapshot: backend && typeof backend.yaverResourceUsage !== "undefined"
                ? (backend.yaverResourceUsage || ({})) : ({})

            function format(value, digits) {
                return Number(value).toLocaleString(Qt.locale("tr_TR"), "f", digits)
            }

            function memoryText(row) {
                if (row.status === "inactive") return "Ayrı süreç yok"
                if (row.status === "in_process") return "Ayrı ölçüm yok"
                if (row.pss_mib === undefined || row.pss_mib === null) return "Bellek ölçülemedi"
                return format(row.pss_mib, 1) + " MiB PSS"
                    + (row.status === "partial" ? " · " + row.pss_count + "/" + row.process_count + " süreç" : "")
            }

            function cpuText(row) {
                if (row.cpu_pct === undefined || row.cpu_pct === null) return ""
                var prefix = row.cpu_count < row.process_count ? "Ölçülen CPU " : "CPU "
                return prefix + "%" + format(row.cpu_pct, 1)
            }

            ActionButton {
                text: "Yaver ile incele"
                quiet: true
                enabled: backend && !backend.busy && Boolean(yaverResources.snapshot.measured_at)
                onClicked: backend.inspectAppContext("health", "application_resources")
            }

            Timer {
                interval: 15000
                running: yaverResources.visible && yaverResources.expanded
                    && yaverResources.Window.visibility !== Window.Minimized
                triggeredOnStart: true
                repeat: true
                onTriggered: {
                    if (backend && typeof backend.refreshYaverResourceUsage === "function")
                        backend.refreshYaverResourceUsage()
                }
            }

            Text {
                Layout.fillWidth: true
                visible: !yaverResources.snapshot.measured_at
                text: "Ölçüm bekleniyor…"
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: theme.textSecondary
                font.pixelSize: theme.fontBody
            }

            Repeater {
                model: yaverResources.snapshot.components || []
                delegate: RowLayout {
                    required property var modelData
                    Layout.fillWidth: true
                    spacing: 12
                    Text {
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        text: modelData.label
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        color: theme.text
                        font.pixelSize: theme.fontBody
                    }
                    Text {
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        horizontalAlignment: Text.AlignRight
                        text: {
                            var cpu = yaverResources.cpuText(modelData)
                            return yaverResources.memoryText(modelData) + (cpu ? " · " + cpu : "")
                        }
                        textFormat: Text.PlainText
                        wrapMode: Text.Wrap
                        color: theme.textSecondary
                        font.pixelSize: theme.fontBody
                    }
                }
            }

            Text {
                Layout.fillWidth: true
                visible: Boolean(yaverResources.snapshot.measured_at)
                text: "PSS, paylaşılan belleğin süreçlere düşen payını gösterir. CPU’da %100 bir çekirdektir. Bileşen başına GPU ölçümü yok."
                textFormat: Text.PlainText
                wrapMode: Text.Wrap
                color: theme.textSecondary
                font.pixelSize: theme.fontSmall
            }
        }

        // ---- CENTRALIZED GUARDIAN SECURITY HERO PROTECTION CARD (Overview Tab) ----
        SurfaceCard {
            id: securityHeroCard
            objectName: "securityStatusCard"
            visible: root.scope === "security"
            Layout.fillWidth: true
            implicitHeight: secHeroCol.implicitHeight + 40
            radius: 16
            color: theme.surface
            readonly property color shieldTone: root.securityHeroColor()
            readonly property string secHeroTier: (root.dashboardSummary && root.dashboardSummary.overall_tier)
                ? String(root.dashboardSummary.overall_tier)
                : String(root.domainBlock.state || "clean")
            border.width: 1
            border.color: securityHeroCard.secHeroTier === "critical"
                ? theme.dangerBorder
                : theme.border

            ColumnLayout {
                id: secHeroCol
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 20 }
                spacing: 16

                // 1. Top-left: Shield icon, protection status title, and short plain description
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 14

                    Rectangle {
                        width: 52; height: 52; radius: 15
                        Layout.alignment: Qt.AlignTop
                        color: Qt.rgba(securityHeroCard.shieldTone.r, securityHeroCard.shieldTone.g, securityHeroCard.shieldTone.b, 0.14)
                        border.width: 1.5
                        border.color: Qt.rgba(securityHeroCard.shieldTone.r, securityHeroCard.shieldTone.g, securityHeroCard.shieldTone.b, 0.45)
                        LineIcon {
                            anchors.centerIn: parent
                            width: 26; height: 26
                            kind: (securityHeroCard.secHeroTier === "critical" || securityHeroCard.secHeroTier === "attention")
                                ? "alert"
                                : "file_shield"
                            ink: securityHeroCard.shieldTone
                        }
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 4
                        Text {
                            objectName: "securityHeroTitle"
                            Layout.fillWidth: true
                            text: root.heroTitle()
                            color: theme.text; font.pixelSize: 22; font.weight: Font.DemiBold
                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                        Text {
                            objectName: "securityHeroSubtitle"
                            Layout.fillWidth: true
                            text: root.securityHeroDescription()
                            color: theme.textSecondary; font.pixelSize: 13
                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                    }
                }

                // 2. Thin horizontal divider line
                Rectangle {
                    Layout.fillWidth: true
                    height: 1
                    color: theme.border
                }

                // 3. Anlık antivirüs row: title + description on left, toggle switch on right
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 14

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 3
                        Text {
                            Layout.fillWidth: true
                            text: "Anlık antivirüs"
                            color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold
                            textFormat: Text.PlainText
                        }
                        Text {
                            objectName: "guardianOverviewAvSubtitle"
                            Layout.fillWidth: true
                            text: !(backend.automation.guardianEnabled && backend.automation.guardianRealtimeEnabled)
                                ? "Temel gerçek zamanlı izleme kapalı olduğu için duraklatıldı."
                                : (backend.automation.guardianAntivirusRealtimeEnabled
                                    ? "Yeni indirilen dosyalar ve fidye yazılımı davranışı anlık taranıyor."
                                    : "Kapalı · Parola, ağ ve sistem bütünlüğü izlemesi bağımsız sürer.")
                            color: theme.muted; font.pixelSize: 12
                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                    }

                    Switch {
                        id: overviewAvSwitch
                        objectName: "guardianOverviewAvSwitch"
                        Layout.alignment: Qt.AlignVCenter
                        Layout.preferredWidth: 52
                        Layout.preferredHeight: 32
                        implicitWidth: 52
                        implicitHeight: 32
                        padding: 4
                        hoverEnabled: true
                        focusPolicy: Qt.StrongFocus
                        checked: backend.automation.guardianAntivirusRealtimeEnabled
                        enabled: backend.automation.guardianEnabled && backend.automation.guardianRealtimeEnabled
                        Accessible.name: "Anlık antivirüs"
                        Accessible.description: checked
                            ? "Açık. Kapatmak için tıklayın."
                            : "Kapalı. Açmak için tıklayın."
                        onToggled: backend.automation.setGuardianAntivirusRealtimeEnabled(checked)
                        indicator: Rectangle {
                            width: 44
                            height: 24
                            radius: 12
                            anchors.centerIn: parent
                            color: overviewAvSwitch.checked
                                ? Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.22)
                                : (overviewAvSwitch.hovered ? theme.buttonHover : theme.background)
                            border.width: overviewAvSwitch.activeFocus ? 2 : 1
                            border.color: overviewAvSwitch.checked
                                ? theme.accent
                                : (overviewAvSwitch.activeFocus ? theme.textSecondary : theme.borderStrong)
                            opacity: overviewAvSwitch.enabled ? 1 : 0.45
                            Behavior on color { ColorAnimation { duration: theme.motion } }
                            Rectangle {
                                x: overviewAvSwitch.checked ? parent.width - width - 4 : 4
                                anchors.verticalCenter: parent.verticalCenter
                                width: 16; height: 16; radius: 8
                                color: overviewAvSwitch.checked ? theme.accent : theme.muted
                                Behavior on x { NumberAnimation { duration: theme.motion } }
                            }
                        }
                        contentItem: Item {}
                    }
                }

                // 4. Bottom row: Equal-width icon buttons (Akıllı Tarama + Güvenliği Güncelle)
                GridLayout {
                    Layout.fillWidth: true
                    columns: securityHeroCard.width >= 460 ? 2 : 1
                    columnSpacing: 12
                    rowSpacing: 10

                    Button {
                        id: smartScanBtn
                        objectName: "guardianScanButton"
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        implicitHeight: 44
                        hoverEnabled: true
                        focusPolicy: Qt.StrongFocus
                        enabled: !backend.automation.busy
                        text: (backend.automation.busy && !root.securityUpdating) ? "Taranıyor…" : "Akıllı Tarama"
                        Accessible.name: text
                        Accessible.onPressAction: { if (enabled) clicked() }
                        onClicked: backend.automation.runGuardianScan()
                        contentItem: Item {
                            clip: true
                            Row {
                                anchors.centerIn: parent
                                spacing: 8
                                LineIcon {
                                    width: 18; height: 18
                                    anchors.verticalCenter: parent.verticalCenter
                                    kind: "radar"
                                    ink: smartScanBtn.enabled ? theme.accentTextOn : theme.subtle
                                }
                                Text {
                                    text: smartScanBtn.text
                                    textFormat: Text.PlainText
                                    color: smartScanBtn.enabled ? theme.accentTextOn : theme.subtle
                                    font.pixelSize: 13; font.weight: Font.DemiBold
                                    anchors.verticalCenter: parent.verticalCenter
                                }
                            }
                        }
                        background: Rectangle {
                            radius: 12
                            color: !smartScanBtn.enabled
                                ? theme.buttonDisabled
                                : (smartScanBtn.down ? Qt.darker(theme.accent, 1.15) : (smartScanBtn.hovered ? theme.accentSoft : theme.accent))
                            border.width: smartScanBtn.activeFocus ? 2 : 1
                            border.color: smartScanBtn.activeFocus ? theme.text : (smartScanBtn.enabled ? theme.accent : theme.border)
                            Behavior on color { ColorAnimation { duration: theme.motion } }
                        }
                    }

                    Button {
                        id: updateAllBtn
                        objectName: "guardianUpdateAllBtn"
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        implicitHeight: 44
                        hoverEnabled: true
                        focusPolicy: Qt.StrongFocus
                        enabled: !backend.automation.busy && !root.securityUpdating
                        text: root.securityUpdating ? "Güncelleniyor…" : "Güvenlik veritabanını güncelle"
                        Accessible.name: text
                        Accessible.onPressAction: { if (enabled) clicked() }
                        onClicked: backend.automation.updateGuardianSecurity()
                        contentItem: Item {
                            clip: true
                            Row {
                                anchors.centerIn: parent
                                spacing: 8
                                LineIcon {
                                    width: 18; height: 18
                                    anchors.verticalCenter: parent.verticalCenter
                                    kind: "refresh"
                                    ink: updateAllBtn.enabled ? theme.accent : theme.subtle
                                }
                                Text {
                                    text: updateAllBtn.text
                                    textFormat: Text.PlainText
                                    color: updateAllBtn.enabled ? theme.text : theme.subtle
                                    font.pixelSize: 13; font.weight: Font.DemiBold
                                    anchors.verticalCenter: parent.verticalCenter
                                }
                            }
                        }
                        background: Rectangle {
                            radius: 12
                            color: !updateAllBtn.enabled
                                ? theme.buttonDisabled
                                : (updateAllBtn.down ? theme.background : (updateAllBtn.hovered ? theme.raised : theme.surfaceAlt))
                            border.width: updateAllBtn.activeFocus ? 2 : 1
                            border.color: updateAllBtn.activeFocus
                                ? theme.accent
                                : (updateAllBtn.hovered && updateAllBtn.enabled ? theme.accent : theme.borderStrong)
                            Behavior on color { ColorAnimation { duration: theme.motion } }
                            Behavior on border.color { ColorAnimation { duration: theme.motion } }
                        }
                    }
                }

                // 4b. Inline bulk update progress & succeeded/failed sources summary
                Rectangle {
                    id: updateStatusStrip
                    objectName: "guardianUpdateProgressStrip"
                    Layout.fillWidth: true
                    visible: root.securityUpdating
                        || Boolean(root.securityUpdateProgress && (root.securityUpdateProgress.status === "ok"
                            || root.securityUpdateProgress.status === "partial"
                            || root.securityUpdateProgress.status === "error"
                            || root.securityUpdateProgress.status === "rolled_back"
                            || root.securityUpdateProgress.status === "offline"))
                    radius: 10
                    color: theme.background
                    border.width: 1
                    border.color: root.securityUpdating
                        ? theme.accentBorder
                        : (root.securityUpdateProgress.status === "error" || root.securityUpdateProgress.status === "rolled_back"
                            ? theme.dangerBorder
                            : (root.securityUpdateProgress.status === "partial" ? theme.warning : theme.borderSubtle))
                    implicitHeight: updStripCol.implicitHeight + 20

                    ColumnLayout {
                        id: updStripCol
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                        spacing: 6

                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            Text {
                                objectName: "guardianUpdateStageText"
                                Layout.fillWidth: true
                                text: String(root.securityUpdateProgress.stage_tr || root.securityUpdateProgress.summary_tr || "")
                                color: theme.text; font.pixelSize: 12; font.weight: Font.Medium
                                wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }
                            Text {
                                visible: root.securityUpdating
                                text: String(root.securityUpdateProgress.completed || 0) + " / " + String(root.securityUpdateProgress.total || 6)
                                color: theme.accent; font.pixelSize: 12; font.weight: Font.DemiBold
                            }
                        }

                        UiProgress {
                            Layout.fillWidth: true
                            visible: root.securityUpdating
                            from: 0
                            to: Math.max(1, Number(root.securityUpdateProgress.total || 6))
                            value: Number(root.securityUpdateProgress.completed || 0)
                        }

                        Text {
                            objectName: "guardianUpdateSucceededText"
                            Layout.fillWidth: true
                            visible: !root.securityUpdating && (root.securityUpdateProgress.succeeded || []).length > 0
                            text: "Başarılı (" + (root.securityUpdateProgress.succeeded || []).length + "): " + root.sourceNamesCsv(root.securityUpdateProgress.succeeded)
                            color: theme.success; font.pixelSize: 12
                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }

                        Text {
                            objectName: "guardianUpdateFailedText"
                            Layout.fillWidth: true
                            visible: !root.securityUpdating && (root.securityUpdateProgress.failed || []).length > 0
                            text: "Başarısız (" + (root.securityUpdateProgress.failed || []).length + "): " + root.sourceNamesCsv(root.securityUpdateProgress.failed)
                            color: theme.danger; font.pixelSize: 12
                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                    }
                }

                // 5. Very bottom: Last security update date and time + full report investigation shortcut
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    LineIcon {
                        width: 14; height: 14
                        kind: "clock"
                        ink: theme.muted
                    }
                    Text {
                        objectName: "guardianLastUpdateText"
                        Layout.fillWidth: true
                        text: root.lastSecurityUpdateText
                            ? ("Son güvenlik veritabanı güncellemesi: " + root.lastSecurityUpdateText)
                            : "Son güvenlik veritabanı güncellemesi: Henüz yapılmadı"
                        color: theme.muted; font.pixelSize: 12
                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                    ActionButton {
                        objectName: "guardianOverviewInvestigateBtn"
                        compact: true; quiet: true
                        enabled: !backend.automation.busy
                        text: "Raporu Yaver ile incele"
                        onClicked: backend.automation.investigateGuardianOverviewWithYaver()
                    }
                }
            }
        }

        // ---- 6-BLOCK PLAIN-TURKISH SECURITY DASHBOARD (Security Overview only) ----
        ColumnLayout {
            id: sixBlocksSection
            objectName: "guardianSixBlocksSection"
            visible: root.scope === "security"
            Layout.fillWidth: true
            spacing: 10

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 2
                    Text {
                        text: "Güvenlik Durumu Özeti (6 Alan)"
                        color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold
                        textFormat: Text.PlainText
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "Zararlı yazılım, doğrulanmış açık, incelenmesi gereken kayıt ve doğrulanamayan paketler birbirine karıştırılmadan ayrı gösterilir."
                        color: theme.muted; font.pixelSize: 12
                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                }
                Text {
                    visible: Boolean(root.dashboardSummary && root.dashboardSummary.updated_at_tr)
                    text: "Güncel: " + String((root.dashboardSummary && root.dashboardSummary.updated_at_tr) || "")
                    color: theme.subtle; font.pixelSize: 12; textFormat: Text.PlainText
                }
            }

            GridLayout {
                objectName: "guardianSixBlocksGrid"
                Layout.fillWidth: true
                columns: root.width >= 760 ? 2 : 1
                columnSpacing: 12
                rowSpacing: 12
                Repeater {
                    model: root.sixBlocks.length
                    delegate: GuardianBlockCard {
                        required property int index
                        blockData: root.sixBlocks[index] || ({})
                    }
                }
            }

        }

        Text {
            visible: root.scope === "security"
            Layout.fillWidth: true
            text: "Koruma Alanları ve Ayrıntılı Kontroller"
            color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold
            textFormat: Text.PlainText
        }

        // Balanced 3x2 / 2x3 / 1x6 Clickable Card Grid (stable integer model keeps delegates/focus/AT-SPI intact across 3s live refreshes!)
        GridLayout {
            Layout.fillWidth: true
            columns: root.width >= 960 ? 3 : (root.width >= 560 ? 2 : 1)
            columnSpacing: 14
            rowSpacing: 14
            Repeater {
                model: root.cardsModel.length
                delegate: SubsystemCard {
                    required property int index
                    cardData: root.cardsModel[index] || ({})
                }
            }
        }

        // Compact Active Findings Section (ONLY shown when there ARE active findings for this scope)
        ColumnLayout {
            Layout.fillWidth: true
            visible: root.scoped(root.activeIssues).length > 0
            spacing: 8
            RowLayout {
                Layout.fillWidth: true
                Text {
                    Layout.fillWidth: true
                    text: root.scope === "security" ? "Aktif güvenlik uyarıları" : "Aktif sağlık sorunları"
                    color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold
                }
                ActionButton {
                    compact: true; quiet: true
                    visible: root.scoped(root.activeIssues).length > 2
                    text: "Tümünü gör (" + root.scoped(root.activeIssues).length + ")"
                    onClicked: root.tab = root.scope === "security" ? 2 : 1
                }
            }
            Repeater {
                model: root.scoped(root.activeIssues).slice(0, 2)
                delegate: IssueCard { required property var modelData; issue: modelData }
            }
        }

        // Health-only Recommendations Card (NEVER shows security recommendations on Sistem Sağlığı!)
        SurfaceCard {
            objectName: "healthRecommendationsCard"
            Layout.fillWidth: true
            visible: root.scope === "health" && root.scanned && root.byDomain(root.activeIssues, "health").length > 0 && (root.scan.health_recommendations_tr || []).length > 0
            implicitHeight: recCol.implicitHeight + 20
            ColumnLayout {
                id: recCol
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                spacing: 4
                Text { text: "Sağlık önerileri"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold }
                Repeater {
                    model: (root.scan.health_recommendations_tr || []).slice(0, 3)
                    delegate: Text {
                        required property var modelData
                        Layout.fillWidth: true
                        text: "• " + String(modelData || "")
                        color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                }
            }
        }
        Item { Layout.preferredHeight: 8 }
    }
}

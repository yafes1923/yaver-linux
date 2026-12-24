import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Donanım Bilgileri — Muhafız standardında eşit boyutlu CPU/GPU/RAM/SSD kartları,
// tutarlı canlı grafikler, sade sensör göstergeleri ve gizli teknik ayrıntılar.
UiScrollView {
    id: page
    Theme { id: theme }
    objectName: "hardwarePage"
    contentWidth: availableWidth
    clip: true
    property var m: backend.metrics
    property var hist: backend.metricHistory
    property var inventory: m.inventory || ({})
    property var hardware: inventory.hardware || ({})
    property var gpu: m.gpu || ({})
    property var disks: inventory.disks || []

    onVisibleChanged: backend.setHardwarePageActive(visible)
    Component.onCompleted: backend.setHardwarePageActive(visible)

    function isNum(v) { return typeof v === "number" && isFinite(v) }
    function isPct(v) { return isNum(v) && v >= 0 && v <= 100 }
    function pctText(v) { return isPct(v) ? "%" + v.toFixed(1) : "Ölçülemiyor" }
    function pctVal(v) { return isPct(v) ? v : 0 }
    function tempText(v) { return isNum(v) && v >= -40 && v <= 160 ? v.toFixed(1) + " °C" : "Ölçülemiyor" }
    function gib(v) { return isNum(v) && v >= 0 ? (v / 1073741824).toFixed(1) + " GiB" : "Ölçülemiyor" }
    function freqText(mhz) { return isNum(mhz) && mhz > 0 ? (mhz >= 1000 ? (mhz / 1000).toFixed(2) + " GHz" : mhz.toFixed(0) + " MHz") : "Ölçülemiyor" }
    function wattText(w) { return isNum(w) && w >= 0 ? w.toFixed(1) + " W" : "Desteklenmiyor" }
    function safeText(v) { return typeof v === "string" && v.length ? v : "Ölçülemiyor" }
    function barColor(v) { return !isPct(v) ? theme.border : v >= 85 ? theme.danger : v >= 65 ? theme.warning : theme.accent }
    function shortName(raw, fallback) {
        var s = String(raw || "").trim()
        if (!s) return fallback || "Ölçülemiyor"
        // Strip verbose PCI vendor/revision annotations (keep full string in Teknik Ayrıntılar)
        s = s.replace(/\s*\(rev\s+[^)]+\)/gi, "")
        var parenIdx = s.indexOf(" (")
        if (parenIdx > 8) s = s.slice(0, parenIdx)
        s = s.replace(/\b(?:8-Core|6-Core|12-Core|16-Core|24-Core|Processor|w\/\s*Radeon.*)\b/gi, "").replace(/\s+/g, " ").trim()
        return s.length > 42 ? s.slice(0, 40) + "…" : s
    }
    function gpuFanText() {
        if (gpu.integrated === true) return "Kendi fanı yok (işlemciyle ortak)"
        var fans = m.gpuFans || []
        if (!fans.length) return "Ölçülemiyor"
        return isNum(fans[0].value) ? fans[0].value.toFixed(0) + " RPM" : "Ölçülemiyor"
    }

    // What the usage figure is computed from; the raw file path says nothing to a reader
    function gpuSourceText() {
        var s = String(gpu.usageSource || "")
        if (s.indexOf("rc6_residency") >= 0) return "Çekirdeğin uyku sayacı (RC6)"
        if (s.indexOf("gpu_busy_percent") >= 0) return "Sürücünün kullanım sayacı"
        return s.length ? s : "Desteklenen sayaç yok"
    }

    ColumnLayout {
        width: Math.max(360, page.availableWidth - 6)
        spacing: 14

        // Compact header bar
        RowLayout {
            Layout.fillWidth: true
            spacing: 10
            ColumnLayout {
                Layout.fillWidth: true
                spacing: 2
                Text { text: "Canlı donanım izleme"; color: theme.text; font.pixelSize: 18; font.weight: Font.DemiBold }
                Text {
                    objectName: "hardwareFreshness"
                    text: page.m.available
                        ? "Son ölçüm: " + page.safeText(page.m.timestamp)
                        : "Canlı ölçüm bekleniyor…"
                    color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText
                    wrapMode: Text.WordWrap; Layout.fillWidth: true
                }
            }
            ActionButton {
                objectName: "resetHardwareHistory"
                text: "Grafiği sıfırla"
                glyph: "refresh"
                compact: true; quiet: true
                onClicked: backend.resetMetricHistory()
            }
        }

        // ---- EQUAL-SIZED 2x2 CPU / GPU / RAM / SSD CARDS ----
        GridLayout {
            Layout.fillWidth: true
            columns: page.availableWidth >= 860 ? 2 : 1
            columnSpacing: 14
            rowSpacing: 14

            // 1. CPU Card
            SurfaceCard {
                objectName: "cpuCard"
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.preferredWidth: 1
                Layout.minimumHeight: 244
                implicitHeight: Math.max(244, cpuCol.implicitHeight + 36)
                radius: theme.radiusCard

                ColumnLayout {
                    id: cpuCol
                    anchors { fill: parent; margins: 18 }
                    spacing: 10

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        Rectangle {
                            width: 36; height: 36; radius: 10
                            color: Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.14)
                            border.color: Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.34)
                            LineIcon { anchors.centerIn: parent; width: 18; height: 18; kind: "chip"; ink: theme.accent }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 1
                            Text { text: "İşlemci (CPU)"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                            Text {
                                Layout.fillWidth: true
                                text: page.shortName(page.m.cpuName, "İşlemci")
                                color: theme.muted; font.pixelSize: 12; elide: Text.ElideRight; textFormat: Text.PlainText
                            }
                        }
                        Text {
                            objectName: "cpuUsageValue"
                            text: page.pctText(page.m.cpu)
                            color: theme.text; font.pixelSize: 22; font.weight: Font.DemiBold; textFormat: Text.PlainText
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true; height: 6; radius: 3; color: theme.background
                        Rectangle { width: parent.width * (page.pctVal(page.m.cpu) / 100.0); height: parent.height; radius: 3; color: page.barColor(page.m.cpu) }
                    }

                    Flow {
                        Layout.fillWidth: true; spacing: 14
                        Text { text: "Sıcaklık: " + page.tempText(page.m.cpuTemp); color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                        Text { text: "Frekans: " + page.freqText(page.m.cpuFreqMhz); color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                        Text { text: "Çekirdek: " + page.safeText(page.hardware["Çekirdek / iş parçacığı"]); color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText }
                    }

                    Item { Layout.fillHeight: true }

                    MetricSparkline {
                        objectName: "cpuSparkline"
                        Layout.fillWidth: true
                        implicitHeight: 68
                        samples: page.hist.cpu || []
                        strokeColor: theme.accent
                        fillColor: Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.14)
                        emptyText: "CPU geçmişi toplanıyor…"
                    }
                }
            }

            // 2. GPU Card
            SurfaceCard {
                objectName: "gpuCard"
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.preferredWidth: 1
                Layout.minimumHeight: 244
                implicitHeight: Math.max(244, gpuCol.implicitHeight + 36)
                radius: theme.radiusCard

                ColumnLayout {
                    id: gpuCol
                    anchors { fill: parent; margins: 18 }
                    spacing: 10

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        Rectangle {
                            width: 36; height: 36; radius: 10
                            color: Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.14)
                            border.color: Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.34)
                            LineIcon { anchors.centerIn: parent; width: 18; height: 18; kind: "screen"; ink: theme.accent }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 1
                            Text { text: "Ekran Kartı (GPU)"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                            Text {
                                Layout.fillWidth: true
                                text: page.shortName(page.gpu.name, "Ekran kartı")
                                color: theme.muted; font.pixelSize: 12; elide: Text.ElideRight; textFormat: Text.PlainText
                            }
                        }
                        Text {
                            objectName: "gpuUsageValue"
                            text: page.pctText(page.gpu.usage)
                            color: theme.text; font.pixelSize: 22; font.weight: Font.DemiBold; textFormat: Text.PlainText
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true; height: 6; radius: 3; color: theme.background
                        Rectangle { width: parent.width * (page.pctVal(page.gpu.usage) / 100.0); height: parent.height; radius: 3; color: page.barColor(page.gpu.usage) }
                    }

                    Flow {
                        Layout.fillWidth: true; spacing: 14
                        Text { objectName: "gpuAwakeNote"; visible: page.gpu.usageKind === "awake"; text: "Yüzde: etkin süre"; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                        Text { visible: page.gpu.integrated === true && page.isNum(page.gpu.coreClockMhz); text: "Frekans: " + page.freqText(page.gpu.coreClockMhz); color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                        Text { text: "Sıcaklık: " + (page.gpu.integrated === true && !page.isNum(page.m.gpuTemp) ? "işlemciyle aynı yongada" : page.tempText(page.m.gpuTemp)); color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                        Text { text: page.gpu.integrated === true ? "Bellek: RAM ile paylaşımlı" : "VRAM: " + (page.isNum(page.gpu.vramTotal) ? page.gib(page.gpu.vramUsed) + " / " + page.gib(page.gpu.vramTotal) : "Ölçülemiyor"); color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                        Text { visible: page.isNum(page.gpu.powerWatts); text: "Güç: " + page.wattText(page.gpu.powerWatts); color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText }
                    }

                    Item { Layout.fillHeight: true }

                    MetricSparkline {
                        objectName: "gpuSparkline"
                        Layout.fillWidth: true
                        implicitHeight: 68
                        samples: page.hist.gpu || []
                        strokeColor: theme.accentSoft
                        fillColor: Qt.rgba(theme.accentSoft.r, theme.accentSoft.g, theme.accentSoft.b, 0.14)
                        emptyText: page.isNum(page.gpu.usage) || page.gpu.usageKind === "awake" ? "GPU geçmişi toplanıyor…" : "Desteklenen GPU sensörü yok"
                    }
                }
            }

            // 3. RAM Card
            SurfaceCard {
                objectName: "ramCard"
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.preferredWidth: 1
                Layout.minimumHeight: 244
                implicitHeight: Math.max(244, ramCol.implicitHeight + 36)
                radius: theme.radiusCard

                ColumnLayout {
                    id: ramCol
                    anchors { fill: parent; margins: 18 }
                    spacing: 10

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        Rectangle {
                            width: 36; height: 36; radius: 10
                            color: Qt.rgba(theme.success.r, theme.success.g, theme.success.b, 0.14)
                            border.color: Qt.rgba(theme.success.r, theme.success.g, theme.success.b, 0.34)
                            LineIcon { anchors.centerIn: parent; width: 18; height: 18; kind: "layers"; ink: theme.success }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 1
                            Text { text: "Bellek (RAM)"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                            Text {
                                Layout.fillWidth: true
                                text: page.gib(page.m.ramUsed) + " / " + page.gib(page.m.ramTotal) + " kullanılıyor"
                                color: theme.muted; font.pixelSize: 12; elide: Text.ElideRight; textFormat: Text.PlainText
                            }
                        }
                        Text {
                            objectName: "ramUsageValue"
                            text: page.pctText(page.m.ram)
                            color: theme.text; font.pixelSize: 22; font.weight: Font.DemiBold; textFormat: Text.PlainText
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true; height: 6; radius: 3; color: theme.background
                        Rectangle { width: parent.width * (page.pctVal(page.m.ram) / 100.0); height: parent.height; radius: 3; color: page.barColor(page.m.ram) }
                    }

                    Flow {
                        Layout.fillWidth: true; spacing: 14
                        Text { text: "Kullanılabilir: " + page.gib(page.m.ramAvailable); color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                        Text { text: "Önbellek: " + page.gib(page.m.ramCached); color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                        Text { text: "Swap: " + (page.isNum(page.m.swapTotal) && page.m.swapTotal > 0 ? page.gib(page.m.swapUsed) + " / " + page.gib(page.m.swapTotal) : "Yok"); color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText }
                    }

                    Item { Layout.fillHeight: true }

                    MetricSparkline {
                        objectName: "ramSparkline"
                        Layout.fillWidth: true
                        implicitHeight: 68
                        samples: page.hist.ram || []
                        strokeColor: theme.success
                        fillColor: Qt.rgba(theme.success.r, theme.success.g, theme.success.b, 0.14)
                        emptyText: "RAM geçmişi toplanıyor…"
                    }
                }
            }

            // 4. SSD / Storage Card
            SurfaceCard {
                objectName: "storageCard"
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.preferredWidth: 1
                Layout.minimumHeight: 244
                implicitHeight: Math.max(244, diskCol.implicitHeight + 36)
                radius: theme.radiusCard

                ColumnLayout {
                    id: diskCol
                    anchors { fill: parent; margins: 18 }
                    spacing: 10

                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        Rectangle {
                            width: 36; height: 36; radius: 10
                            color: Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.14)
                            border.color: Qt.rgba(theme.accent.r, theme.accent.g, theme.accent.b, 0.34)
                            LineIcon { anchors.centerIn: parent; width: 18; height: 18; kind: "disk"; ink: theme.accent }
                        }
                        ColumnLayout {
                            Layout.fillWidth: true; spacing: 1
                            Text { text: "Depolama"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                            Text {
                                Layout.fillWidth: true
                                text: page.disks.length > 0
                                    ? (page.shortName(page.disks[0].model, "Disk") + " · " + page.safeText(page.disks[0].type))
                                    : ("Kök (/): " + page.gib(page.m.diskUsed) + " / " + page.gib(page.m.diskTotal))
                                color: theme.muted; font.pixelSize: 12; elide: Text.ElideRight; textFormat: Text.PlainText
                            }
                        }
                        Text {
                            text: page.pctText(page.m.disk)
                            color: theme.text; font.pixelSize: 22; font.weight: Font.DemiBold; textFormat: Text.PlainText
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true; height: 6; radius: 3; color: theme.background
                        Rectangle { width: parent.width * (page.pctVal(page.m.disk) / 100.0); height: parent.height; radius: 3; color: page.barColor(page.m.disk) }
                    }

                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        Repeater {
                            model: page.disks
                            delegate: ColumnLayout {
                                required property var modelData
                                objectName: "physicalDiskBlock"
                                Layout.fillWidth: true
                                spacing: 6
                                Repeater {
                                    model: (modelData.partitions || []).slice(0, 3)
                                    delegate: ColumnLayout {
                                        required property var modelData
                                        objectName: "diskPartitionRow"
                                        Layout.fillWidth: true
                                        spacing: 3
                                        RowLayout {
                                            Layout.fillWidth: true
                                            Text { text: modelData.mountpoint + " (" + modelData.fstype + ")"; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                                            Item { Layout.fillWidth: true }
                                            Text { text: modelData.usedGiB.toFixed(1) + " / " + modelData.totalGiB.toFixed(1) + " GiB (%" + modelData.percent.toFixed(0) + ")"; color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText }
                                        }
                                        Rectangle {
                                            Layout.fillWidth: true; height: 5; radius: 3; color: theme.background
                                            Rectangle { width: parent.width * (page.pctVal(modelData.percent) / 100.0); height: parent.height; radius: 3; color: page.barColor(modelData.percent) }
                                        }
                                    }
                                }
                            }
                        }
                    }

                    Item { Layout.fillHeight: true }
                }
            }
        }

        // ---- CLEAN SENSOR INDICATORS CARD ----
        SurfaceCard {
            objectName: "thermalSummaryCard"
            Layout.fillWidth: true
            implicitHeight: thermalCol.implicitHeight + 32
            radius: theme.radiusCard

            ColumnLayout {
                id: thermalCol
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 16 }
                spacing: 12

                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    LineIcon { width: 18; height: 18; kind: "thermometer"; ink: theme.accent }
                    Text { text: "Sıcaklık Sensörleri"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
                    Item { Layout.fillWidth: true }
                    Text {
                        text: (page.m.temperatures || []).length > 0 ? ((page.m.temperatures || []).length + " sensör okunuyor") : "Sensör bekleniyor"
                        color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText
                    }
                }

                Flow {
                    Layout.fillWidth: true
                    spacing: 10
                    Repeater {
                        model: {
                            var out = []
                            if (page.isNum(page.m.cpuTemp)) out.push({label: "CPU", value: page.m.cpuTemp})
                            if (page.isNum(page.m.gpuTemp)) out.push({label: "GPU", value: page.m.gpuTemp})
                            if (page.isNum(page.gpu.memTemp)) out.push({label: "GPU Bellek", value: page.gpu.memTemp})
                            var allT = page.m.temperatures || []
                            var nvmeAdded = false
                            var boardAdded = false
                            for (var i = 0; i < allT.length && out.length < 6; i++) {
                                var t = allT[i]
                                if (!t || !page.isNum(t.value) || t.vendorDefined) continue
                                var nm = String(t.name || "").toLowerCase()
                                var lb = String(t.label || "").toLowerCase()
                                if ((nm.indexOf("nvme") >= 0 || lb.indexOf("composite") >= 0) && !nvmeAdded) {
                                    out.push({label: "NVMe SSD", value: t.value, warn: t.max, crit: t.crit})
                                    nvmeAdded = true
                                } else if (nm === "acpitz" && !boardAdded) {
                                    out.push({label: "Sistem (ACPI)", value: t.value, warn: t.max, crit: t.crit})
                                    boardAdded = true
                                } else if (nm.indexOf("iwlwifi") === 0) {
                                    out.push({label: "Wi-Fi kartı", value: t.value, warn: 90, crit: 105})
                                }
                            }
                            return out
                        }
                        delegate: Rectangle {
                            required property var modelData
                            readonly property real val: Number(modelData.value)
                            readonly property real warnAt: page.isNum(modelData.warn) ? modelData.warn : 70
                            readonly property real critAt: page.isNum(modelData.crit) ? modelData.crit : 85
                            readonly property color pillColor: val >= critAt ? theme.danger : (val >= warnAt ? theme.warning : theme.success)
                            radius: 10
                            color: theme.background
                            border.color: Qt.rgba(pillColor.r, pillColor.g, pillColor.b, 0.45)
                            implicitWidth: pillRow.implicitWidth + 22
                            implicitHeight: 36
                            RowLayout {
                                id: pillRow
                                anchors.centerIn: parent
                                spacing: 8
                                Rectangle { width: 7; height: 7; radius: 3.5; color: pillColor }
                                Text { text: String(modelData.label || ""); color: theme.textSecondary; font.pixelSize: 12; font.weight: Font.Medium; textFormat: Text.PlainText }
                                Text { text: page.tempText(val); color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                            }
                        }
                    }
                }
            }
        }

        // ---- COLLAPSIBLE TECHNICAL HARDWARE DETAILS (Hidden by default) ----
        RowLayout {
            Layout.fillWidth: true
            UiCheck {
                id: showDetails
                objectName: "hardwareDetailsToggle"
                text: "Teknik donanım ayrıntılarını göster"
                checked: false
            }
            Item { Layout.fillWidth: true }
        }

        ColumnLayout {
            objectName: "hardwareTechnicalDetails"
            visible: showDetails.checked
            Layout.fillWidth: true
            spacing: 14

            GridLayout {
                Layout.fillWidth: true
                columns: page.availableWidth >= 860 ? 2 : 1
                columnSpacing: 14
                rowSpacing: 14

                KeyValueCard {
                    title: "İşlemci Teknik Ayrıntıları"
                    glyph: "chip"
                    rows: [
                        { label: "Tam model", value: page.safeText(page.m.cpuName) },
                        { label: "Çekirdek / iş parçacığı", value: page.safeText(page.hardware["Çekirdek / iş parçacığı"]) },
                        { label: "Anlık / Maks frekans", value: page.freqText(page.m.cpuFreqMhz) + " / " + page.freqText(page.m.cpuFreqMaxMhz) },
                        { label: "Sıcaklık", value: page.tempText(page.m.cpuTemp) }
                    ]
                }
                KeyValueCard {
                    title: "Ekran Kartı Teknik Ayrıntıları"
                    glyph: "screen"
                    rows: [
                        { label: "Tam model", value: page.safeText(page.gpu.name) },
                        { label: "VRAM", value: page.gpu.integrated === true ? "Paylaşımlı sistem belleği" : page.isNum(page.gpu.vramTotal) ? page.gib(page.gpu.vramUsed) + " / " + page.gib(page.gpu.vramTotal) : "Ölçülemiyor" },
                        { label: "Çekirdek / Bellek saati", value: page.freqText(page.gpu.coreClockMhz) + " / " + (page.gpu.integrated === true ? "RAM ile ortak" : page.freqText(page.gpu.memClockMhz)) },
                        { label: "Güç / Sınır", value: page.gpu.integrated === true && !page.isNum(page.gpu.powerWatts) ? String(page.gpu.powerGap || "Sürücü bu değeri vermiyor") : page.wattText(page.gpu.powerWatts) + " / " + page.wattText(page.gpu.powerCapWatts) },
                        { label: "Fan", value: page.gpuFanText() },
                        { label: "Ölçüm kaynağı", value: page.gpuSourceText() }
                    ]
                }
                KeyValueCard {
                    title: "Bellek ve Disk Teknik Bilgileri"
                    glyph: "disk"
                    rows: [
                        { label: "Toplam / Kullanılabilir RAM", value: page.gib(page.m.ramTotal) + " / " + page.gib(page.m.ramAvailable) },
                        { label: "Önbellek + tampon", value: page.gib(page.m.ramCached) },
                        { label: "Swap", value: page.isNum(page.m.swapTotal) && page.m.swapTotal > 0 ? page.gib(page.m.swapUsed) + " / " + page.gib(page.m.swapTotal) : "Yapılandırılmamış" },
                        { label: "Fiziksel diskler", value: page.safeText(page.hardware.Depolama) }
                    ]
                }
                KeyValueCard {
                    title: "Anakart ve BIOS"
                    glyph: "driver"
                    rows: [
                        { label: "Bilgisayar", value: String(page.hardware.Bilgisayar || "Üretici model adını yazmamış") },
                        { label: "Anakart", value: page.safeText(page.hardware.Anakart) },
                        { label: "BIOS", value: page.safeText(page.hardware.BIOS) },
                        { label: "SMART durumu", value: "Sistem Sağlığı ekranından denetlenir" }
                    ]
                }
            }

            Text { text: "Tüm hwmon sensör kaynakları"; color: theme.muted; font.pixelSize: 13; font.weight: Font.DemiBold }
            GridLayout {
                Layout.fillWidth: true
                columns: page.availableWidth >= 860 ? 2 : 1
                columnSpacing: 12; rowSpacing: 10
                Repeater {
                    model: showDetails.checked ? (page.m.temperatures || []) : []
                    delegate: SurfaceCard {
                        required property var modelData
                        Layout.fillWidth: true
                        implicitHeight: sCol.implicitHeight + 22
                        radius: 12
                        ColumnLayout {
                            id: sCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 11 }
                            spacing: 3
                            RowLayout {
                                Layout.fillWidth: true
                                Text { Layout.fillWidth: true; text: modelData.name + " · " + modelData.label; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; elide: Text.ElideRight }
                                Text { text: page.tempText(modelData.value); color: theme.accent; font.pixelSize: 12; font.weight: Font.DemiBold }
                            }
                            Text {
                                Layout.fillWidth: true
                                text: "Kaynak: " + page.safeText(modelData.source)
                                    + (page.isNum(modelData.max) ? " · Uyarı: " + page.tempText(modelData.max) : "")
                                    + (page.isNum(modelData.crit) ? " · Kritik: " + page.tempText(modelData.crit) : "")
                                color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }
                        }
                    }
                }
            }
        }
    }
}

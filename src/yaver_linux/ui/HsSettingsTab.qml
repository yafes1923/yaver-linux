import QtQuick
import QtQuick.Layouts

// Part of HealthSecurityPage; "root" and "theme" are that page's.
UiScrollView {
    id: rScroll
    ColumnLayout {
        width: rScroll.availableWidth - 4
        spacing: 14

        SurfaceCard {
            objectName: "guardianSettingsCard"
            Layout.fillWidth: true
            implicitHeight: setCol.implicitHeight + 28
            ColumnLayout {
                id: setCol
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                spacing: 10
                Text {
                    text: root.scope === "security" ? "Koruma ve izleme ayarları" : "Sağlık izleme ayarları"
                    color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold
                }
                UiSwitch {
                    objectName: "guardianEnableSwitch"
                    text: "Arka planda düzenli sistem sağlığı denetimi (5 dakikada bir)"
                    checked: backend.automation.guardianEnabled
                    onToggled: backend.automation.setGuardianEnabled(checked)
                }
                UiSwitch {
                    objectName: "guardianRealtimeSwitch"
                    visible: root.scope === "security"
                    text: "Temel gerçek zamanlı izleme (parola, sistem bütünlüğü, ağ)"
                    checked: backend.automation.guardianRealtimeEnabled
                    enabled: backend.automation.guardianEnabled
                    onToggled: backend.automation.setGuardianRealtimeEnabled(checked)
                }
                UiSwitch {
                    objectName: "guardianAntivirusRealtimeSwitch"
                    visible: root.scope === "security"
                    text: "Anlık antivirüs dosya ve indirme taraması"
                    checked: backend.automation.guardianAntivirusRealtimeEnabled
                    enabled: backend.automation.guardianEnabled && backend.automation.guardianRealtimeEnabled
                    onToggled: backend.automation.setGuardianAntivirusRealtimeEnabled(checked)
                }
                Text {
                    objectName: "guardianAntivirusRealtimeNote"
                    visible: root.scope === "security"
                    Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12
                    text: backend.automation.guardianAntivirusRealtimeEnabled
                        ? "Açık: Yeni indirilen dosyalar ve fidye yazılımı davranışı anlık taranır. Kapattığınızda ilgili tarama işçisi durur; parola, bütünlük, ağ ve sistem sağlığı izlemesi bağımsız sürer."
                        : "Kapalı: Antivirüs anlık tarama işçisi çalışmıyor (yeni kurulumda varsayılan kapalı). Parola kasaları, sistem bütünlüğü, ağ ve sistem sağlığı izlemesi bağımsız olarak devam eder."
                }
                UiSwitch {
                    objectName: "guardianContinuousDaemonSwitch"
                    visible: root.scope === "security"
                    text: "Yaver kapalıyken de koru"
                    checked: Boolean(root.daemonStatus.active && root.daemonStatus.enabled)
                    onToggled: backend.automation.setGuardianContinuousDaemon(checked)
                }
                Text {
                    visible: root.scope === "security"
                    Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12
                    text: String(root.daemonStatus.label_tr || "")
                }
                UiSwitch {
                    objectName: "guardianSpokenSwitch"
                    text: "Kritik olaylarda sesli uyarı ver"
                    checked: backend.automation.guardianSpokenCritical
                    onToggled: backend.automation.setGuardianSpokenCritical(checked)
                }
                ColumnLayout {
                    id: scanSchedCard
                    objectName: "scanScheduleSettingsCard"
                    visible: root.scope === "security"
                    Layout.fillWidth: true
                    spacing: 8
                    readonly property var qSched: backend.automation.guardianQuickScanSchedule || ({enabled: true, frequency: "daily", hour: 13})
                    readonly property var fSched: backend.automation.guardianFullScanSchedule || ({enabled: true, frequency: "weekly", weekday: 6, hour: 21})
                    readonly property var defStatus: backend.automation.guardianDeferredScanStatus || ({})
                    readonly property var quickFreqKeys: ["off", "daily", "every_3_days", "weekly"]
                    readonly property var quickFreqLabels: ["Kapalı", "Günlük", "3 günde bir", "Haftalık"]
                    readonly property var fullFreqKeys: ["off", "weekly", "biweekly", "monthly"]
                    readonly property var fullFreqLabels: ["Kapalı", "Haftalık", "2 haftada bir", "Aylık"]
                    readonly property var weekdayLabels: ["Pazartesi", "Salı", "Çarşamba", "Perşembe", "Cuma", "Cumartesi", "Pazar"]
                    readonly property var hourLabels: ["00:00", "01:00", "02:00", "03:00", "04:00", "05:00", "06:00", "07:00", "08:00", "09:00", "10:00", "11:00", "12:00", "13:00", "14:00", "15:00", "16:00", "17:00", "18:00", "19:00", "20:00", "21:00", "22:00", "23:00"]
                    Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle }
                    Text {
                        text: "Otomatik dosya tarama zamanlaması"
                        color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                    }
                    Flow {
                        Layout.fillWidth: true
                        spacing: 10
                        Row {
                            spacing: 6
                            Text { text: "Hızlı tarama"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter }
                            UiCombo { label: "Hızlı tarama sıklığı"
                                id: quickFreqCombo
                                objectName: "guardianQuickScanFreqCombo"
                                implicitWidth: 130
                                model: scanSchedCard.quickFreqLabels
                                currentIndex: {
                                    var sc = scanSchedCard.qSched
                                    if (!sc || sc.enabled === false) return 0
                                    var idx = scanSchedCard.quickFreqKeys.indexOf(String(sc.frequency || "daily"))
                                    return idx >= 0 ? idx : 1
                                }
                                onActivated: backend.automation.setGuardianScanSchedule("quick", scanSchedCard.quickFreqKeys[currentIndex], quickHourCombo.currentIndex, 0)
                            }
                            UiCombo { label: "Hızlı tarama saati"
                                id: quickHourCombo
                                objectName: "guardianQuickScanHourCombo"
                                implicitWidth: 92
                                enabled: quickFreqCombo.currentIndex > 0
                                model: scanSchedCard.hourLabels
                                currentIndex: Math.max(0, Math.min(23, Number(scanSchedCard.qSched.hour !== undefined ? scanSchedCard.qSched.hour : 13)))
                                onActivated: backend.automation.setGuardianScanSchedule("quick", scanSchedCard.quickFreqKeys[quickFreqCombo.currentIndex], currentIndex, 0)
                            }
                        }
                        Row {
                            spacing: 6
                            Text { text: "Tam tarama"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter }
                            UiCombo { label: "Tam tarama sıklığı"
                                id: fullFreqCombo
                                objectName: "guardianFullScanFreqCombo"
                                implicitWidth: 135
                                model: scanSchedCard.fullFreqLabels
                                currentIndex: {
                                    var sc = scanSchedCard.fSched
                                    if (!sc || sc.enabled === false) return 0
                                    var idx = scanSchedCard.fullFreqKeys.indexOf(String(sc.frequency || "weekly"))
                                    return idx >= 0 ? idx : 1
                                }
                                onActivated: backend.automation.setGuardianScanSchedule("full", scanSchedCard.fullFreqKeys[currentIndex], fullHourCombo.currentIndex, fullDayCombo.currentIndex)
                            }
                            UiCombo { label: "Tam tarama günü"
                                id: fullDayCombo
                                objectName: "guardianFullScanDayCombo"
                                implicitWidth: 112
                                enabled: fullFreqCombo.currentIndex > 0
                                model: scanSchedCard.weekdayLabels
                                currentIndex: Math.max(0, Math.min(6, Number(scanSchedCard.fSched.weekday !== undefined ? scanSchedCard.fSched.weekday : 6)))
                                onActivated: backend.automation.setGuardianScanSchedule("full", scanSchedCard.fullFreqKeys[fullFreqCombo.currentIndex], fullHourCombo.currentIndex, currentIndex)
                            }
                            UiCombo { label: "Tam tarama saati"
                                id: fullHourCombo
                                objectName: "guardianFullScanHourCombo"
                                implicitWidth: 92
                                enabled: fullFreqCombo.currentIndex > 0
                                model: scanSchedCard.hourLabels
                                currentIndex: Math.max(0, Math.min(23, Number(scanSchedCard.fSched.hour !== undefined ? scanSchedCard.fSched.hour : 21)))
                                onActivated: backend.automation.setGuardianScanSchedule("full", scanSchedCard.fullFreqKeys[fullFreqCombo.currentIndex], currentIndex, fullDayCombo.currentIndex)
                            }
                        }
                    }
                    Text {
                        Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12
                        text: "Oyun veya yüksek işlemci/ekran kartı yükünde ağır taramalar otomatik ertelenir; sıcaklık yükseldiğinde yavaşlatılır. Değişmeyen temiz dosyalar yeni imzalar gelene kadar tekrar taranmaz."
                    }
                    Text {
                        visible: Boolean(scanSchedCard.defStatus && scanSchedCard.defStatus.reason_tr)
                        Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.warning; font.pixelSize: 12
                        text: "Son erteleme: " + String(scanSchedCard.defStatus.mode_tr || "Tarama") + " — " + String(scanSchedCard.defStatus.reason_tr || "")
                            + (scanSchedCard.defStatus.at_tr ? " (" + scanSchedCard.defStatus.at_tr + ")" : "")
                    }
                }
                ColumnLayout {
                    objectName: "accessMonitorCard"
                    visible: root.scope === "security"
                    Layout.fillWidth: true
                    spacing: 6
                    readonly property var acc: backend.automation.guardianAccessMonitor || ({})
                    Text {
                        text: "Muhafız çekirdek koruması (isteğe bağlı)"
                        color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                    }
                    Text {
                        Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.textSecondary; font.pixelSize: 12
                        text: (parent.acc.unavailable_tr || parent.acc.label_tr || "") + "\nParola kasalarını ve /etc/shadow dosyasını hangi uygulamanın açtığını gösterir. "
                            + "Dosya içeriklerini okumaz, hiçbir şeyi engellemez. Kurulum Polkit onayı ister."
                    }
                    RowLayout {
                        ActionButton {
                            objectName: "installAccessMonitor"
                            text: parent.parent.acc.installed ? "Muhafız korumasını güncelle" : "Muhafız korumasını etkinleştir (Polkit onayı)"
                            primary: !parent.parent.acc.installed
                            enabled: !backend.automation.guardianAccessBusy && !parent.parent.acc.unavailable_tr
                            onClicked: backend.automation.installGuardianAccessMonitor()
                        }
                        ActionButton {
                            objectName: "uninstallAccessMonitor"
                            text: "Kaldır"
                            quiet: true
                            visible: !!parent.parent.acc.installed
                            enabled: !backend.automation.guardianAccessBusy
                            onClicked: backend.automation.uninstallGuardianAccessMonitor()
                        }
                    }
                    Text {
                        Layout.fillWidth: true
                        visible: Boolean(parent.acc.technical_detail)
                        wrapMode: Text.WordWrap
                        color: theme.subtle
                        font.pixelSize: 12
                        font.family: "monospace"
                        textFormat: Text.PlainText
                        text: String(parent.acc.technical_detail || "")
                    }
                }
                ColumnLayout {
                    objectName: "threatFeedsSettingsCard"
                    visible: root.scope === "security"
                    Layout.fillWidth: true
                    spacing: 6
                    Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle }
                    Text {
                        text: "Otomatik tehdit veritabanı güncellemeleri"
                        color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                    }
                    UiSwitch {
                        objectName: "guardianFeedAutoSwitch"
                        text: "Tehdit veritabanını otomatik güncelle (4 saatte bir)"
                        checked: root.feedState.auto_update_enabled !== false
                        onToggled: backend.automation.setGuardianFeedAutoUpdate(checked)
                    }
                    UiSwitch {
                        objectName: "guardianYaraForgeSwitch"
                        text: "YARA-Forge kurallarını kullan"
                        checked: root.feedState.yara_forge_enabled !== false
                        onToggled: backend.automation.setGuardianYaraForgeEnabled(checked)
                    }
                    UiSwitch {
                        objectName: "guardianEngineAutoUpdateSwitch"
                        text: "Tarama motorunu otomatik güncelle"
                        checked: root.feedState.engine_auto_update_enabled !== false
                        onToggled: backend.automation.setGuardianEngineAutoUpdate(checked)
                    }
                    Text {
                        Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.muted; font.pixelSize: 12
                        text: "Her güncelleme önce test edilir; sorun çıkarsa önceki sürüme dönülür."
                    }
                    Flow {
                        Layout.fillWidth: true
                        spacing: 8
                        visible: Boolean(root.feedState.has_previous_backup)
                        ActionButton {
                            objectName: "guardianRollbackFeedsBtn"
                            compact: true; quiet: true
                            enabled: !backend.automation.busy && !root.securityUpdating
                            text: "Önceki veritabanı sürümüne dön"
                            onClicked: backend.automation.rollbackGuardianFeeds()
                        }
                    }
                    Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle; Layout.topMargin: 4 }
                    Text {
                        text: "abuse.ch tehdit akışları (isteğe bağlı)"
                        color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                    }
                    Text {
                        Layout.fillWidth: true; wrapMode: Text.WordWrap; color: theme.textSecondary; font.pixelSize: 12
                        readonly property var acFeed: (root.feedState.feeds && root.feedState.feeds.abuse_ch) ? root.feedState.feeds.abuse_ch : ({})
                        readonly property var acSrc: acFeed.sources || ({})
                        text: (root.feedState.abuse_ch_key_configured
                            ? ("Anahtar KWallet'ta kayıtlı."
                               + (acFeed.status === "ok"
                                  ? (" (ThreatFox: " + Number(acSrc.threatfox || 0) + " · MalwareBazaar: " + Number(acSrc.malwarebazaar || 0) + " · URLhaus: " + Number(acSrc.urlhaus || 0) + ")")
                                  : " İlk güncelleme bekleniyor."))
                            : "auth.abuse.ch üzerinden ücretsiz Auth-Key alıp buraya yapıştırın. Anahtar yalnız KWallet'ta saklanır.")
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        SettingInput {
                            id: abuseChKeyInput
                            objectName: "abuseChKeyInput"
                            Layout.fillWidth: true
                            echoMode: TextInput.Password
                            placeholderText: root.feedState.abuse_ch_key_configured ? "Yeni Auth-Key ile değiştir…" : "abuse.ch ücretsiz Auth-Key yapıştırın"
                        }
                        ActionButton {
                            objectName: "saveAbuseChKeyBtn"
                            compact: true; primary: true
                            enabled: abuseChKeyInput.text.trim().length >= 8
                            text: "KWallet'a kaydet"
                            onClicked: {
                                backend.automation.saveAbuseChApiKey(abuseChKeyInput.text.trim())
                                abuseChKeyInput.text = ""
                            }
                        }
                        ActionButton {
                            objectName: "clearAbuseChKeyBtn"
                            compact: true; quiet: true
                            visible: Boolean(root.feedState.abuse_ch_key_configured)
                            text: "Anahtarı sil"
                            onClicked: backend.automation.clearAbuseChApiKey()
                        }
                    }
                }
                Text {
                    Layout.fillWidth: true
                    text: root.scope === "security"
                        ? "Yenileme sıklığı: Sistem sağlığı 5 dk · SSD kontrolü günde bir · Tehdit veritabanı 4 saatte bir · Hızlı tarama günlük · Tam tarama haftalık · Gerçek zamanlı olaylar anında algılanır."
                        : "Yenileme sıklığı: Sayfa açıkken canlı değerler 3 sn · Sistem sağlığı taraması 5 dk · Ayrıntılı SSD SMART kontrolü günde bir · Kritik olaylar anında."
                    color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                }
            }
        }

        // Health-specific thresholds & custom monitoring rules live inside İzleme Ayarları
        ColumnLayout {
            Layout.fillWidth: true
            visible: root.scope === "health"
            spacing: 12

            Text { text: "Yerleşik donanım eşikleri"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
            SurfaceCard {
                Layout.fillWidth: true
                implicitHeight: thrFlow.implicitHeight + 24
                Flow {
                    id: thrFlow
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                    spacing: 10
                    Row { spacing: 6; Text { text: "İşlemci uyarı °C"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter } SettingInput { id: thrCpu; implicitWidth: 70; text: String(backend.automation.guardianThresholds.cpu_temp_warn_c || 85) } }
                    Row { spacing: 6; Text { text: "GPU uyarı °C"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter } SettingInput { id: thrGpu; implicitWidth: 70; text: String(backend.automation.guardianThresholds.gpu_edge_warn_c || 85) } }
                    Row { spacing: 6; Text { text: "Disk doluluk %"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter } SettingInput { id: thrDisk; implicitWidth: 70; text: String(backend.automation.guardianThresholds.disk_used_pct_warn || 85) } }
                    Row { spacing: 6; Text { text: "En az boş RAM %"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter } SettingInput { id: thrRam; implicitWidth: 70; text: String(backend.automation.guardianThresholds.ram_avail_pct_warn || 12) } }
                    ActionButton {
                        objectName: "saveThresholdsButton"
                        text: "Eşikleri kaydet"
                        onClicked: backend.automation.updateGuardianThresholds(
                            root.sayi(thrCpu.text || "85"), root.sayi(thrGpu.text || "85"),
                            root.sayi(thrDisk.text || "85"), root.sayi(thrRam.text || "12"))
                    }
                }
            }

            CollapsibleCard {
                Layout.fillWidth: true
                title: "Yeni özel izleme kuralı"
                subtitle: "Bir ölçüm belirli bir süre eşiği aşınca bildirim gönderir."
                glyph: "bulb"
                toggleObjectName: "newRuleToggle"
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    SettingInput { id: nrTitle; objectName: "newRuleTitle"; Layout.fillWidth: true; placeholderText: "Kural adı (ör. Uzun süreli yüksek bellek)" }
                    Flow {
                        Layout.fillWidth: true
                        spacing: 8
                        ColumnLayout {
                            spacing: 3
                            Text { text: "Ölçüm"; color: theme.muted; font.pixelSize: 12 }
                            UiCombo { label: "Ölçüm"; id: nrMetric; objectName: "newRuleMetric"; implicitWidth: 220; model: (backend.automation.guardianRuleMetrics || []).map(function(m) { return m.label + " (" + m.unit + ")" }) }
                        }
                        ColumnLayout {
                            spacing: 3
                            Text { text: "Koşul"; color: theme.muted; font.pixelSize: 12 }
                            UiCombo { label: "Koşul"; id: nrOp; implicitWidth: 80; model: root.ops }
                        }
                        ColumnLayout {
                            spacing: 3
                            Text { text: "Eşik"; color: theme.muted; font.pixelSize: 12 }
                            SettingInput { id: nrThr; objectName: "newRuleThreshold"; implicitWidth: 90; placeholderText: "ör. 90" }
                        }
                        ColumnLayout {
                            spacing: 3
                            Text { text: "Kesintisiz süre (sn)"; color: theme.muted; font.pixelSize: 12 }
                            SettingInput { id: nrSust; objectName: "newRuleSustain"; implicitWidth: 130; placeholderText: "0 = hemen"; text: "300" }
                        }
                        ColumnLayout {
                            spacing: 3
                            Text { text: "Önem"; color: theme.muted; font.pixelSize: 12 }
                            UiCombo { label: "Önem"; id: nrSev; implicitWidth: 120; model: root.severities.map(function(s) { return s.label }); currentIndex: 1 }
                        }
                        ColumnLayout {
                            spacing: 3
                            Text { text: " "; font.pixelSize: 12 }
                            ActionButton {
                                objectName: "createRuleButton"
                                text: "Kuralı ekle"
                                primary: true
                                enabled: nrThr.text.length > 0 && nrMetric.currentIndex >= 0
                                onClicked: {
                                    var m = backend.automation.guardianRuleMetrics[nrMetric.currentIndex]
                                    backend.automation.createGuardianRule({
                                        title: nrTitle.text, metric: m.key, op: root.ops[nrOp.currentIndex],
                                        threshold: root.sayi(nrThr.text), sustained_seconds: parseInt(nrSust.text || "0"),
                                        severity: root.severities[nrSev.currentIndex].key
                                    })
                                    nrTitle.text = ""; nrThr.text = ""
                                }
                            }
                        }
                    }
                }
            }

            Text { text: "Özel kurallar (" + backend.automation.guardianCustomRules.length + ")"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold }
            EmptyState {
                Layout.fillWidth: true
                visible: backend.automation.guardianCustomRules.length === 0
                glyph: "bulb"
                text: "Henüz özel kural yok. Yukarıdan veya sohbetten ekleyebilirsiniz."
            }
            Repeater {
                model: backend.automation.guardianCustomRules
                delegate: SurfaceCard {
                    id: ruleCard
                    required property var modelData
                    readonly property bool editing: root.editingRuleId === modelData.id
                    Layout.fillWidth: true
                    implicitHeight: ruleCol.implicitHeight + 20
                    opacity: modelData.enabled === false ? 0.72 : 1
                    ColumnLayout {
                        id: ruleCol
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                        spacing: 6
                        RowLayout {
                            Layout.fillWidth: true
                            spacing: 8
                            UiSwitch {
                                objectName: "ruleEnabled_" + modelData.id
                                Layout.fillWidth: false
                                checked: modelData.enabled !== false
                                Accessible.name: "Kural etkin: " + (modelData.title || "")
                                onToggled: backend.automation.setGuardianRuleEnabled(modelData.id, checked)
                            }
                            ColumnLayout {
                                Layout.fillWidth: true
                                spacing: 1
                                Text { Layout.fillWidth: true; text: modelData.title || "Özel kural"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; wrapMode: Text.WordWrap }
                                Text {
                                    Layout.fillWidth: true
                                    text: (modelData.metric_label_tr || modelData.metric) + " " + (modelData.op || ">=") + " " + modelData.threshold + (modelData.unit || "")
                                        + ((modelData.sustained_seconds || 0) > 0 ? " · " + root.minutes(modelData.sustained_seconds) + " boyunca" : " · anında")
                                        + " · " + ({critical: "Kritik", high: "Yüksek", medium: "Orta", low: "Düşük"}[modelData.severity] || "Yüksek")
                                    color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap
                                }
                            }
                            ActionButton { compact: true; quiet: true; text: ruleCard.editing ? "Vazgeç" : "Düzenle"; onClicked: root.editingRuleId = ruleCard.editing ? "" : modelData.id }
                            ActionButton { objectName: "deleteRule_" + modelData.id; compact: true; quiet: true; tone: "danger"; visible: root.deletingRuleId !== modelData.id; text: "Sil"; onClicked: root.deletingRuleId = modelData.id }
                            ActionButton { objectName: "confirmDeleteRule_" + modelData.id; compact: true; tone: "danger"; visible: root.deletingRuleId === modelData.id; text: "Evet, sil"; onClicked: { root.deletingRuleId = ""; backend.automation.removeGuardianRule(modelData.id) } }
                            ActionButton { compact: true; quiet: true; visible: root.deletingRuleId === modelData.id; text: "Vazgeç"; onClicked: root.deletingRuleId = "" }
                        }
                        Flow {
                            Layout.fillWidth: true
                            visible: ruleCard.editing
                            spacing: 8
                            Row { spacing: 6; Text { text: "Ad"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter } SettingInput { id: erTitle; implicitWidth: 220; text: modelData.title || "" } }
                            Row { spacing: 6; Text { text: "Koşul"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter } UiCombo { label: "Koşul"; id: erOp; implicitWidth: 80; model: root.ops; currentIndex: Math.max(0, root.ops.indexOf(modelData.op || ">")) } }
                            Row { spacing: 6; Text { text: "Eşik"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter } SettingInput { id: erThr; implicitWidth: 85; text: String(modelData.threshold) } }
                            Row { spacing: 6; Text { text: "Süre (sn)"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter } SettingInput { id: erSust; implicitWidth: 95; text: String(modelData.sustained_seconds || 0) } }
                            Row { spacing: 6; Text { text: "Önem"; color: theme.textSecondary; font.pixelSize: 12; height: 34; verticalAlignment: Text.AlignVCenter } UiCombo { label: "Önem"; id: erSev; implicitWidth: 110; model: root.severities.map(function(s) { return s.label }); currentIndex: Math.max(0, root.severities.map(function(s) { return s.key }).indexOf(modelData.severity || "high")) } }
                            ActionButton {
                                text: "Kaydet"; primary: true
                                onClicked: {
                                    var ruleId = modelData.id
                                    var changes = { title: erTitle.text, op: root.ops[erOp.currentIndex], threshold: root.sayi(erThr.text), sustained_seconds: parseInt(erSust.text || "0"), severity: root.severities[erSev.currentIndex].key }
                                    root.editingRuleId = ""
                                    backend.automation.updateGuardianRule(ruleId, changes)
                                }
                            }
                        }
                    }
                }
            }
        }
        Item { Layout.preferredHeight: 6 }
    }
}

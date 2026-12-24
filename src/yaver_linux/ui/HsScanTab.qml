import QtQuick
import QtQuick.Layouts
import QtQuick.Dialogs

// Part of HealthSecurityPage; "root" and "theme" are that page's.
UiScrollView {
    id: scanTabScroll
    FolderPicker {
        id: scanFolderDialog
        title: "Taranacak klasörü seçin"
        onAccepted: customScanInput.text = backend.automation.localPathFromUrl(selectedFolder.toString())
    }
    FileDialog {
        id: scanFileDialog
        title: "Taranacak dosyayı seçin"
        fileMode: FileDialog.OpenFile
        acceptLabel: "Seç"; rejectLabel: "Vazgeç"
        onAccepted: customScanInput.text = backend.automation.localPathFromUrl(selectedFile.toString())
    }
    ColumnLayout {
        width: scanTabScroll.availableWidth - 4
        spacing: 14
        // Security Scan Center + Engine Telemetry + Progress/Cancel (Security scope only)
        SurfaceCard {
            objectName: "guardianScanCenterCard"
            Layout.fillWidth: true
            visible: root.scope === "security"
            implicitHeight: scanCenterCol.implicitHeight + 28
            ColumnLayout {
                id: scanCenterCol
                readonly property var sigs: root.enginesStatus.signatures || root.feedState.signatures || ({})
                readonly property int known: Number(sigs.total_signatures || sigs.malware_signatures || 0)
                readonly property bool narrow: known > 0 && known < 1000
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                spacing: 10
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 10
                    ColumnLayout {
                        Layout.fillWidth: true
                        spacing: 3
                        Text { text: "Tarama"; color: theme.text; font.pixelSize: 18; font.weight: Font.DemiBold }
                        Text {
                            objectName: "guardianEnginesSummaryText"
                            Layout.fillWidth: true
                            readonly property int total: scanCenterCol.known
                            text: (root.enginesStatus.active_engines_tr || "Yerleşik Muhafız")
                                + (total > 0 ? " · " + root.fmtCount(total) + " imza" : "")
                                + (root.feedState.last_success_tr && root.feedState.last_success_tr !== "—" ? " · güncellendi " + root.feedState.last_success_tr : " · imzalar henüz indirilmedi")
                            color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap
                        }
                        Text {
                            objectName: "guardianNarrowScanNote"
                            Layout.fillWidth: true
                            visible: scanCenterCol.narrow
                            text: "Tarama kapsamı çok dar: yalnız birkaç yerleşik kural var, yaygın zararlıların çoğu tanınmaz. Genel Bakış’taki “Güvenlik veritabanını güncelle” kapsamı genişletir; tam bir virüs taraması için ClamAV kurulu olmalıdır."
                            color: theme.warning; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                        Text {
                            objectName: "guardianScanPrivacyNote"
                            Layout.fillWidth: true
                            text: "Parola kasaları, SSH/GPG anahtarları ve tarayıcı parola/çerez dosyaları gizlilik için taranmaz; bu dosyalara erişim Gizlilik ve Parola Koruması ile izlenir."
                            color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                        }
                    }
                    Flow {
                        spacing: 8
                        ActionButton {
                            objectName: "guardianQuickScanBtn"
                            compact: true; primary: true
                            enabled: !backend.automation.busy
                            text: "Hızlı Tarama"
                            onClicked: backend.automation.runMalwareScan("quick", "")
                        }
                        ActionButton {
                            objectName: "guardianFullScanBtn"
                            compact: true
                            enabled: !backend.automation.busy
                            text: "Tam Tarama"
                            onClicked: backend.automation.runMalwareScan("full", "")
                        }
                        ActionButton {
                            objectName: "guardianScheduleScanBtn"
                            compact: true; quiet: true
                            enabled: !backend.automation.busy
                            text: "Günlük Zamanla"
                            onClicked: backend.automation.scheduleGuardianScan("daily", "21:00")
                        }
                        ActionButton {
                            objectName: "guardianStopScanBtn"
                            compact: true; tone: "danger"
                            visible: Boolean(root.scanProgress.running)
                            text: "Taramayı durdur"
                            onClicked: backend.automation.stopMalwareScan()
                        }
                    }
                }
                // Live Scan Progress Bar (visible during active scan)
                ColumnLayout {
                    objectName: "guardianScanProgressBox"
                    Layout.fillWidth: true
                    visible: Boolean(root.scanProgress.running)
                    spacing: 4
                    RowLayout {
                        Layout.fillWidth: true
                        Text {
                            Layout.fillWidth: true
                            text: "Taranıyor: " + (root.scanProgress.current || "…")
                            color: theme.textSecondary; font.pixelSize: 12; elide: Text.ElideMiddle
                        }
                        Text {
                            text: String(root.scanProgress.scanned || 0) + (root.scanProgress.total > 0 ? " / " + root.scanProgress.total : " dosya")
                            color: theme.accent; font.pixelSize: 12; font.weight: Font.DemiBold
                        }
                    }
                    UiProgress {
                        Layout.fillWidth: true
                        from: 0; to: Math.max(1, Number(root.scanProgress.total || 1))
                        value: Number(root.scanProgress.scanned || 0)
                        indeterminate: Number(root.scanProgress.total || 0) === 0
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    SettingInput {
                        id: customScanInput
                        objectName: "guardianCustomScanPath"
                        Layout.fillWidth: true
                        placeholderText: "Özel tarama: dosya veya klasör seçin ya da yol yazın"
                    }
                    ActionButton {
                        objectName: "guardianPickFolderBtn"
                        compact: true
                        enabled: !backend.automation.busy
                        text: "Klasör seç…"
                        onClicked: scanFolderDialog.open()
                    }
                    ActionButton {
                        objectName: "guardianPickFileBtn"
                        compact: true
                        enabled: !backend.automation.busy
                        text: "Dosya seç…"
                        onClicked: scanFileDialog.open()
                    }
                    ActionButton {
                        objectName: "guardianCustomScanBtn"
                        compact: true
                        enabled: !backend.automation.busy && customScanInput.text.trim().length > 0
                        text: "Tara"
                        onClicked: backend.automation.runMalwareScan("custom", customScanInput.text.trim())
                    }
                }
            }
        }

        // Last scan result: coverage and findings
        SurfaceCard {
            objectName: "guardianScanResultCard"
            Layout.fillWidth: true
            visible: !root.scanProgress.running && Boolean(root.lastFileScan.scanned_at_tr)
            implicitHeight: scanResCol.implicitHeight + 28
            ColumnLayout {
                id: scanResCol
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 14 }
                spacing: 8
                readonly property int hits: Number(root.lastFileScan.confirmed_count || 0) + Number(root.lastFileScan.suspected_count || 0)
                RowLayout {
                    spacing: 10
                    LineIcon {
                        width: 22; height: 22
                        kind: (scanResCol.hits > 0 || root.lastFileScan.cancelled) ? "alert" : "check"
                        ink: Number(root.lastFileScan.confirmed_count || 0) > 0 ? theme.danger
                            : (scanResCol.hits > 0 ? theme.warning : (root.lastFileScan.cancelled ? theme.muted : theme.success))
                    }
                    Text {
                        objectName: "guardianScanResultTitle"
                        text: root.lastFileScan.cancelled ? "Tarama durduruldu"
                            : (scanResCol.hits > 0 ? (scanResCol.hits + " bulgu") : (scanCenterCol.narrow ? "Bilinen kurallarla eşleşen dosya yok" : "Tehdit bulunamadı"))
                        color: theme.text; font.pixelSize: 18; font.weight: Font.DemiBold
                    }
                }
                Text {
                    objectName: "guardianScanCoverageText"
                    Layout.fillWidth: true
                    text: String(root.lastFileScan.mode_tr || "") + " · " + String(root.lastFileScan.scanned_files || 0)
                        + (root.lastFileScan.cancelled ? " / " + String(root.lastFileScan.total_files || 0) : "") + " dosya · "
                        + Math.round(Number(root.lastFileScan.duration_ms || 0) / 1000) + " sn · " + String(root.lastFileScan.scanned_at_tr || "")
                    color: theme.textSecondary; font.pixelSize: 13; wrapMode: Text.WordWrap
                }
                Text {
                    Layout.fillWidth: true
                    visible: Boolean(root.lastFileScan.limit_reached)
                    text: "Dosya sınırına ulaşıldı; kalan dosyalar için Özel tarama kullanın."
                    color: theme.warning; font.pixelSize: 12; wrapMode: Text.WordWrap
                }
                Text {
                    Layout.fillWidth: true
                    visible: Number(root.lastFileScan.skipped_credential_stores || 0) > 0
                    text: "Parola ve anahtar depoları gizlilik için taranmadı (şifreli içerik; Muhafız bunları ayrıca gerçek zamanlı korur)."
                    color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap
                }
                Repeater {
                    model: root.lastFileScan.findings || []
                    delegate: Text {
                        required property var modelData
                        Layout.fillWidth: true
                        text: "• " + String(modelData.title_tr || "") + (modelData.path ? "  —  " + modelData.path : "")
                        color: modelData.finding_class === "confirmed" ? theme.danger : theme.warning
                        font.pixelSize: 12; elide: Text.ElideMiddle
                    }
                }
                ActionButton {
                    visible: scanResCol.hits > 0
                    compact: true
                    text: "Tehditleri incele"
                    onClicked: root.tab = 2
                }
            }
        }
        Item { Layout.preferredHeight: 6 }
    }
}

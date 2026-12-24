import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ColumnLayout {
    id: aboutRoot
    objectName: "aboutSettingsPage"
    spacing: 12
    Theme { id: theme }

    // 1. Uygulama kimliği ve açık kaynak bilgisi
    SurfaceCard {
        Layout.fillWidth: true
        implicitHeight: identityCol.implicitHeight + 36
        ColumnLayout {
            id: identityCol
            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 18
            spacing: 14

            RowLayout {
                Layout.fillWidth: true
                spacing: 16
                Rectangle {
                    width: 72; height: 72; radius: 16
                    color: "transparent"
                    Image {
                        objectName: "aboutLogoImage"
                        anchors.fill: parent
                        source: Qt.resolvedUrl("../assets/yaver-linux.png")
                        sourceSize.width: 144; sourceSize.height: 144
                        fillMode: Image.PreserveAspectFit
                        smooth: true; mipmap: true
                    }
                }
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 4
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 10
                        Text {
                            objectName: "aboutAppNameText"
                            text: backend.about ? backend.about.appName : "Yaver Linux"
                            color: theme.text
                            font.pixelSize: 22
                            font.weight: Font.DemiBold
                        }
                        Rectangle {
                            objectName: "aboutVersionBadge"
                            radius: 9
                            implicitHeight: 22
                            implicitWidth: verLbl.implicitWidth + 14
                            color: theme.selectedBg
                            border.color: theme.accent
                            Text {
                                id: verLbl
                                objectName: "aboutVersionText"
                                anchors.centerIn: parent
                                text: "v" + (backend.about ? backend.about.appVersion : "0.1.0")
                                color: theme.accent
                                font.pixelSize: 12
                                font.weight: Font.DemiBold
                            }
                        }
                    }
                    Text {
                        objectName: "aboutDescriptionText"
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
                        text: backend.about ? backend.about.appDescription : ""
                        color: theme.textSecondary
                        font.pixelSize: 13
                    }
                    Text {
                        objectName: "aboutOriginDeveloperText"
                        Layout.fillWidth: true
                        wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
                        text: "Geliştirici: " + (backend.about ? backend.about.developer : "Enes Yücel")
                            + " · " + (backend.about ? backend.about.originText : "Türkiye'de geliştirilen açık kaynak yazılım")
                        color: theme.muted
                        font.pixelSize: 12
                    }
                    Text {
                        objectName: "aboutLicenseText"
                        Layout.fillWidth: true
                        textFormat: Text.PlainText
                        text: "Lisans: " + (backend.about ? backend.about.licenseSpdx : "GPL-3.0-or-later")
                        color: theme.muted
                        font.pixelSize: 12
                    }
                }
            }

            Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle }

            Flow {
                Layout.fillWidth: true
                spacing: 8
                ActionButton {
                    objectName: "aboutCheckUpdatesBtn"
                    text: (backend.appUpdates && backend.appUpdates.checking) ? "Denetleniyor…" : "Güncellemeleri denetle"
                    primary: true
                    enabled: !!backend.appUpdates && !backend.appUpdates.checking && !backend.appUpdates.installing
                    onClicked: backend.appUpdates.checkNow()
                }
                ActionButton {
                    objectName: "aboutReleaseNotesBtn"
                    text: "Sürüm notları"
                    quiet: true
                    onClicked: releaseNotesDialog.open()
                }
                ActionButton {
                    objectName: "aboutGitHubBtn"
                    text: "GitHub kaynak kodu ↗"
                    quiet: true
                    onClicked: if (backend.about) backend.about.openGitHubSource()
                }
                ActionButton {
                    objectName: "aboutFeedbackBtn"
                    text: "Görüş ve öneri gönder ↗"
                    quiet: true
                    onClicked: if (backend.about) backend.about.openFeedback()
                }
                ActionButton {
                    objectName: "aboutReportBugBtn"
                    text: "Hata bildir"
                    quiet: true
                    onClicked: {
                        if (backend.about) {
                            backend.about.prepareBugReport(bugDescArea.text, bugIncludeSysCheck.checked)
                        }
                        bugReportDialog.open()
                    }
                }
                ActionButton {
                    objectName: "aboutPrivacyLicensesBtn"
                    text: "Gizlilik ve üçüncü taraf lisansları"
                    quiet: true
                    onClicked: privacyLicensesDialog.open()
                }
            }

            Text {
                objectName: "aboutFeedbackNoteText"
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                text: backend.about ? backend.about.feedbackChannelNote : ""
                color: theme.subtle
                font.pixelSize: 12
            }
            Text {
                objectName: "aboutStatusText"
                visible: text.length > 0
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                text: backend.about ? backend.about.statusMessage : ""
                color: theme.accentSoft
                font.pixelSize: 12
            }
        }
    }

    // 2. Uygulama güncellemeleri (Sistem ve bileşen güncellemelerinden bağımsız)
    SurfaceCard {
        objectName: "aboutAppUpdatesCard"
        visible: !!backend.appUpdates
        Layout.fillWidth: true
        implicitHeight: appUpdCol.implicitHeight + 36
        ColumnLayout {
            id: appUpdCol
            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top; anchors.margins: 18
            spacing: 10

            RowLayout {
                Layout.fillWidth: true
                spacing: 8
                Text {
                    text: "Yaver Linux Uygulama Güncellemeleri"
                    color: theme.text
                    font.pixelSize: 15
                    font.weight: Font.DemiBold
                    Layout.fillWidth: true
                }
                Rectangle {
                    visible: backend.appUpdates && backend.appUpdates.updateAvailable
                    radius: 8
                    implicitHeight: 22
                    implicitWidth: updTypeLbl.implicitWidth + 12
                    color: (backend.appUpdates && backend.appUpdates.mandatoryActive) ? theme.dangerBg : theme.selectedBg
                    border.color: (backend.appUpdates && backend.appUpdates.mandatoryActive) ? theme.danger : theme.accent
                    Text {
                        id: updTypeLbl
                        objectName: "aboutUpdateLevelText"
                        anchors.centerIn: parent
                        text: backend.appUpdates ? backend.appUpdates.updateLevelLabel : ""
                        color: (backend.appUpdates && backend.appUpdates.mandatoryActive) ? theme.danger : theme.accent
                        font.pixelSize: 12
                        font.weight: Font.DemiBold
                    }
                }
            }

            Text {
                objectName: "aboutAppUpdateStatusText"
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                text: backend.appUpdates && backend.appUpdates.statusMessage.length > 0
                    ? backend.appUpdates.statusMessage
                    : ("Kurulu sürüm: v" + (backend.appUpdates ? backend.appUpdates.currentVersion : "0.1.0")
                        + " · Yalnızca imzalı kararlı GitHub sürümleri kabul edilir. Sistem ve bileşen güncellemelerinden ayrıdır.")
                color: (backend.appUpdates && backend.appUpdates.errorMessage.length > 0 && !backend.appUpdates.offline)
                    ? theme.warning
                    : theme.textSecondary
                font.pixelSize: 12
            }

            ColumnLayout {
                visible: backend.appUpdates && backend.appUpdates.installing
                Layout.fillWidth: true
                spacing: 6
                UiProgress {
                    objectName: "aboutUpdateProgressBar"
                    Layout.fillWidth: true
                    from: 0; to: 1
                    value: backend.appUpdates ? backend.appUpdates.progress : 0
                }
                Text {
                    objectName: "aboutUpdateStageText"
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    text: backend.appUpdates ? backend.appUpdates.stageMessage : ""
                    color: theme.muted
                    font.pixelSize: 12
                }
            }

            Flow {
                Layout.fillWidth: true
                spacing: 8
                ActionButton {
                    objectName: "aboutInstallUpdateBtn"
                    visible: backend.appUpdates && backend.appUpdates.updateAvailable && !backend.appUpdates.restartRequired
                    text: backend.appUpdates && backend.appUpdates.installing ? "Güncelleniyor…" : ("Şimdi Güncelle (v" + (backend.appUpdates ? backend.appUpdates.availableVersion : "") + ")")
                    primary: true
                    enabled: backend.appUpdates && !backend.appUpdates.installing && !backend.busy
                    onClicked: backend.appUpdates.startUpdate()
                }
                ActionButton {
                    objectName: "aboutCancelUpdateBtn"
                    visible: backend.appUpdates && backend.appUpdates.installing
                    text: "İptal"
                    quiet: true
                    onClicked: backend.appUpdates.cancelUpdate()
                }
                ActionButton {
                    objectName: "aboutRestartAppBtn"
                    visible: backend.appUpdates && backend.appUpdates.restartRequired
                    text: "Yaver'i Yeniden Başlat"
                    primary: true
                    onClicked: backend.appUpdates.restartNow()
                }
                ActionButton {
                    objectName: "aboutRollbackAppBtn"
                    visible: backend.appUpdates && backend.appUpdates.canRollback && !backend.appUpdates.installing
                    text: "Önceki Sürüme Geri Dön (v" + (backend.appUpdates ? backend.appUpdates.lastBackupVersion : "") + ")"
                    quiet: true
                    enabled: !backend.busy
                    onClicked: backend.appUpdates.rollback()
                }
            }

            Text {
                objectName: "aboutUpdateHistoryText"
                visible: text.length > 0
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                font.pixelSize: 11
                color: theme.muted
                text: backend.appUpdates && backend.appUpdates.historyText.length > 0
                    ? "Güncelleme geçmişi\n" + backend.appUpdates.historyText : ""
            }

            Text {
                Layout.fillWidth: true
                wrapMode: Text.WordWrap
                font.pixelSize: 12
                color: theme.subtle
                text: "Güncellemeler hesaplarınızı, hafızanızı, öğrenme kayıtlarınızı ve ayarlarınızı korur; başarısız olursa otomatik geri döner ve bilgisayarı yeniden başlatmaz."
            }
        }
    }

    // Sürüm notları penceresi
    UiDialog {
        id: releaseNotesDialog
        objectName: "aboutReleaseNotesDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        modal: true
        width: Math.min(parent ? parent.width - 48 : 660, 660)
        height: Math.min(parent ? parent.height - 64 : 460, 460)
        title: "Sürüm Notları · Yaver Linux v" + (backend.appUpdates && backend.appUpdates.updateAvailable ? backend.appUpdates.availableVersion : (backend.about ? backend.about.appVersion : "0.1.0"))
        footer: UiDialogActions {
            ActionButton { text: "GitHub Releases ↗"; quiet: true; onClicked: if (backend.about) backend.about.openReleaseNotesPage() }
            ActionButton { text: "Kapat"; primary: true; onClicked: releaseNotesDialog.close() }
        }
        UiScrollView {
            anchors.fill: parent
            contentWidth: availableWidth
            Text {
                objectName: "aboutReleaseNotesContent"
                width: parent.width
                wrapMode: Text.WordWrap
                textFormat: Text.PlainText
                color: theme.text
                font.pixelSize: 12
                text: (backend.appUpdates && backend.appUpdates.releaseNotes.length > 0)
                    ? ("Güncelleme türü: " + backend.appUpdates.updateLevelLabel + "\n"
                        + (backend.appUpdates.publishedAt ? ("Yayın tarihi: " + backend.appUpdates.publishedAt + "\n") : "")
                        + "\n" + backend.appUpdates.releaseNotes)
                    : ("Kurulu sürüm: Yaver Linux v" + (backend.about ? backend.about.appVersion : "0.1.0")
                        + "\n\nYaver Linux açık kaynak KDE Plasma masaüstü asistanıdır. "
                        + "Yeni kararlı sürümler yayınlandığında Türkçe sürüm notları burada gösterilir.")
            }
        }
    }

    // Hata bildirimi ve arındırılmış sistem raporu önizleme penceresi (onay olmadan göndermez!)
    UiDialog {
        id: bugReportDialog
        objectName: "aboutBugReportDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        modal: true
        width: Math.min(parent ? parent.width - 48 : 700, 700)
        height: Math.min(parent ? parent.height - 64 : 560, 560)
        title: "Hata Bildir (Kişisel Verilerden Arındırılmış Önizleme)"
        footer: UiDialogActions {
            ActionButton {
                objectName: "copyBugReportBtn"
                text: "Raporu kopyala"
                quiet: true
                onClicked: if (backend.about) backend.about.copyBugReport(backend.about.bugReportPreview)
            }
            ActionButton {
                objectName: "approveOpenBugReportBtn"
                text: "İnceledim · GitHub Issues'ta aç ↗"
                primary: true
                onClicked: {
                    if (backend.about) {
                        backend.about.openApprovedBugReport(bugTitleInput.text, backend.about.bugReportPreview)
                    }
                    bugReportDialog.close()
                }
            }
            ActionButton { text: "Vazgeç"; quiet: true; onClicked: bugReportDialog.close() }
        }
        ColumnLayout {
            anchors.fill: parent
            spacing: 8
            Text {
                Layout.fillWidth: true; wrapMode: Text.WordWrap; font.pixelSize: 12; color: theme.muted
                text: "Gizlilik güvencesi: Siz inceleyip onaylamadan hiçbir rapor, günlük, ekran görüntüsü veya kişisel veri gönderilmez."
            }
            SettingInput {
                id: bugTitleInput
                objectName: "bugReportTitleInput"
                Layout.fillWidth: true
                placeholderText: "Kısa hata başlığı (ör. Ayarlar ekranında ses önizleme uyarısı)"
            }
            SettingArea {
                id: bugDescArea
                objectName: "bugReportDescArea"
                Layout.fillWidth: true
                implicitHeight: 74
                placeholderText: "Sorunu ve tekrarlama adımlarını kısaca yazın (isteğe bağlı)…"
                onTextChanged: if (backend.about) backend.about.prepareBugReport(text, bugIncludeSysCheck.checked)
            }
            UiCheck {
                id: bugIncludeSysCheck
                objectName: "bugIncludeSystemInfoCheck"
                text: "Kişisel verilerden arındırılmış sistem özetini rapora ekle (isteğe bağlı)"
                checked: true
                onToggled: if (backend.about) backend.about.prepareBugReport(bugDescArea.text, checked)
            }
            Text { text: "Gönderilecek arındırılmış metin önizlemesi:"; color: theme.textSecondary; font.pixelSize: 12; font.weight: Font.Medium }
            Rectangle {
                Layout.fillWidth: true
                Layout.fillHeight: true
                radius: 8
                color: theme.surfaceAlt
                border.color: theme.borderSubtle
                UiScrollView {
                    anchors.fill: parent
                    anchors.margins: 8
                    contentWidth: availableWidth
                    Text {
                        objectName: "bugReportPreviewText"
                        width: parent.width
                        wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
                        color: theme.text
                        font.pixelSize: 12
                        text: backend.about ? backend.about.bugReportPreview : ""
                    }
                }
            }
        }
    }

    // Gizlilik ve üçüncü taraf lisansları penceresi
    UiDialog {
        id: privacyLicensesDialog
        objectName: "aboutPrivacyLicensesDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        modal: true
        width: Math.min(parent ? parent.width - 48 : 700, 700)
        height: Math.min(parent ? parent.height - 64 : 540, 540)
        title: "Gizlilik ve Üçüncü Taraf Lisansları"
        footer: UiDialogActions {
            ActionButton { text: "Kapat"; primary: true; onClicked: privacyLicensesDialog.close() }
        }
        UiScrollView {
            anchors.fill: parent
            contentWidth: availableWidth
            ColumnLayout {
                width: parent.width
                spacing: 12
                Text {
                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    color: theme.text; font.pixelSize: 12
                    text: backend.about ? backend.about.privacySummary : ""
                }
                Rectangle { Layout.fillWidth: true; height: 1; color: theme.borderSubtle }
                Text {
                    text: "Üçüncü Taraf Bileşenler ve Lisanslar (THIRD_PARTY_NOTICES.md)"
                    color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                }
                Text {
                    objectName: "aboutThirdPartyNoticesText"
                    Layout.fillWidth: true; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    color: theme.textSecondary; font.pixelSize: 12
                    text: backend.about ? backend.about.thirdPartyNotices : ""
                }
            }
        }
    }
}

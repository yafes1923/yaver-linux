import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Window

// Experiences, profiles, proposals and research. Shown by LearningCenterPage, whose `root`, `lrn` and `theme` it uses.
ColumnLayout {
    objectName: "learningAdvancedPanel"
    spacing: 12

    SurfaceCard {
        Layout.fillWidth: true
        implicitHeight: advHeaderCol.implicitHeight + 24
        color: theme.surfaceAlt
        border.color: theme.accentBorder

        ColumnLayout {
            id: advHeaderCol
            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
            spacing: 8

            RowLayout {
                Layout.fillWidth: true
                Text {
                    Layout.fillWidth: true
                    text: "Gelişmiş Ayrıntılar"
                    color: theme.text
                    font.pixelSize: 15
                    font.weight: Font.DemiBold
                    textFormat: Text.PlainText
                }
                ActionButton {
                    compact: true
                    quiet: true
                    text: "Ana sekmelere dön"
                    onClicked: root.advancedDetailsOpen = false
                }
            }

            Flow {
                Layout.fillWidth: true
                spacing: 8
                TabAction {
                    objectName: "tabLearningExperiences"
                    text: root.countLabel("Deneyimler", root.cnt.episodes)
                    selected: root.advancedSubTab === 0
                    onClicked: root.advancedSubTab = 0
                }
                TabAction {
                    objectName: "tabLearningProfiles"
                    text: root.countLabel("Profiller", root.cnt.profiles_total)
                    selected: root.advancedSubTab === 1
                    onClicked: root.advancedSubTab = 1
                }
                TabAction {
                    objectName: "tabLearningProposals"
                    text: root.countLabel("Geliştirme Önerileri ve Araştırma", root.cnt.proposals_awaiting)
                    selected: root.advancedSubTab === 2
                    onClicked: root.advancedSubTab = 2
                }
            }
        }
    }

    StackLayout {
        Layout.fillWidth: true
        Layout.fillHeight: true
        currentIndex: root.advancedSubTab

        // --- GELİŞMİŞ 0: DENEYİMLER ---
        UiScrollView {
            id: episodesScroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentWidth: availableWidth
            ColumnLayout {
                width: Math.max(0, episodesScroll.availableWidth - 10)
                spacing: 12

                EmptyState {
                    visible: root.episodesModel.length === 0
                    Layout.fillWidth: true
                    Layout.topMargin: 32
                    glyph: "logs"
                    text: "Henüz kaydedilmiş görev deneyimi yok."
                }

                Repeater {
                    model: root.episodesModel
                    delegate: SurfaceCard {
                        required property var modelData
                        Layout.fillWidth: true
                        implicitHeight: epCol.implicitHeight + 30
                        ColumnLayout {
                            id: epCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 15 }
                            spacing: 8
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10
                                Text {
                                    Layout.fillWidth: true
                                    text: String(modelData.goal_display_tr || modelData.goal_signature || "Görev")
                                    color: theme.text
                                    font.pixelSize: 15
                                    font.weight: Font.DemiBold
                                    wrapMode: Text.WordWrap
                                    textFormat: Text.PlainText
                                }
                                Rectangle {
                                    implicitWidth: epPill.implicitWidth + 14
                                    implicitHeight: 22
                                    radius: 9
                                    readonly property color pillTone: root.outcomeTone(modelData.outcome_class)
                                    color: Qt.rgba(pillTone.r, pillTone.g, pillTone.b, 0.16)
                                    border.width: 1
                                    border.color: Qt.rgba(pillTone.r, pillTone.g, pillTone.b, 0.45)
                                    Text { id: epPill; anchors.centerIn: parent; text: root.outcomeLabel(modelData.outcome_class); color: parent.pillTone; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                }
                            }
                            Text {
                                Layout.fillWidth: true
                                text: "Kullanılan yöntem: " + String(modelData.method_summary_tr || "Doğrudan yanıt")
                                color: theme.textSecondary
                                font.pixelSize: 12
                                wrapMode: Text.WordWrap
                                textFormat: Text.PlainText
                            }
                            Flow {
                                Layout.fillWidth: true
                                spacing: 8
                                Text {
                                    width: Math.min(parent.width, Math.max(200, parent.width - 210))
                                    text: String(modelData.provider_tr || "")
                                        + " · Süre: " + String(modelData.duration_tr || "—")
                                        + (modelData.user_corrected ? " · Düzeltmenizle güncellendi" : "")
                                        + " · " + String(modelData.created_tr || "")
                                    color: theme.muted
                                    font.pixelSize: 12
                                    wrapMode: Text.WordWrap
                                    textFormat: Text.PlainText
                                }
                                ActionButton {
                                    compact: true
                                    quiet: true
                                    text: root.expandedEpisodeId === modelData.id ? "Ayrıntıyı gizle" : "Teknik ayrıntılar"
                                    onClicked: root.expandedEpisodeId = (root.expandedEpisodeId === modelData.id ? "" : String(modelData.id || ""))
                                }
                                ActionButton {
                                    compact: true
                                    tone: "danger"
                                    text: "Sil"
                                    onClicked: root.requestConfirm(
                                        "delete_episode",
                                        String(modelData.id || ""),
                                        "Deneyim kaydını sil",
                                        "Bu görev deneyimi kaydı kalıcı olarak silinecek.",
                                        true
                                    )
                                }
                            }
                            Rectangle {
                                visible: root.expandedEpisodeId === modelData.id
                                Layout.fillWidth: true
                                implicitHeight: epTechTxt.implicitHeight + 16
                                clip: true
                                radius: 8
                                color: theme.codeBg
                                border.width: 1
                                border.color: theme.borderSubtle
                                Text {
                                    id: epTechTxt
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                    text: String(modelData.technical_details_tr || "")
                                    color: theme.textSecondary
                                    font.family: "monospace"
                                    font.pixelSize: 12
                                    wrapMode: Text.WordWrap
                                    textFormat: Text.PlainText
                                }
                            }
                        }
                    }
                }
            }
        }

        // --- GELİŞMİŞ 1: TEKNİK VE DONANIM PROFİLLERİ (Bölüm 8 tekil profil sıfırlama dahil) ---
        UiScrollView {
            id: profilesScroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentWidth: availableWidth
            ColumnLayout {
                width: Math.max(0, profilesScroll.availableWidth - 10)
                spacing: 14

                RowLayout {
                    Layout.fillWidth: true
                    Text {
                        Layout.fillWidth: true
                        text: "Yeterli ölçüm toplanmadan erken normal davranış sonucu üretilmez. Bir donanım profili sapma nedeniyle duraklatılsa bile yalnızca o profil etkilenir; genel öğrenme çalışmaya devam eder."
                        color: theme.muted
                        font.pixelSize: 12
                        wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
                    }
                    ActionButton {
                        objectName: "profilesTechToggleBtn"
                        compact: true
                        quiet: true
                        text: root.profilesTechExpanded ? "Teknik ayrıntıları gizle" : "Teknik ayrıntıları göster"
                        onClicked: root.profilesTechExpanded = !root.profilesTechExpanded
                    }
                }

                GridLayout {
                    Layout.fillWidth: true
                    columns: root.width >= 900 ? 2 : 1
                    columnSpacing: 14
                    rowSpacing: 14

                    // Uygulama Hız Profilleri
                    SurfaceCard {
                        Layout.fillWidth: true
                        Layout.alignment: Qt.AlignTop
                        implicitHeight: deskCol.implicitHeight + 34
                        ColumnLayout {
                            id: deskCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 17 }
                            spacing: 12
                            RowLayout {
                                Layout.fillWidth: true
                                Text { Layout.fillWidth: true; text: "Uygulama Hız Profilleri"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                ActionButton {
                                    compact: true
                                    quiet: true
                                    text: "Tümünü Sıfırla"
                                    onClicked: root.requestConfirm("reset_desktop", "", "Uygulama hız profillerini sıfırla", "Eski ölçümler önce yedeğe alınır; Yaver yeni başlangıç ölçümüyle baştan öğrenir.", true)
                                }
                            }
                            Text {
                                Layout.fillWidth: true
                                text: "Her uygulama için en hızlı ve en az ekran görüntüsü isteyen kontrol yöntemi önceliklendirilir; ekran izinleri ve onay sınırları değişmez."
                                color: theme.muted
                                font.pixelSize: 12
                                wrapMode: Text.WordWrap
                                textFormat: Text.PlainText
                            }
                            EmptyState { visible: root.desktopProfilesModel.length === 0; Layout.fillWidth: true; glyph: "gauge"; text: "Henüz uygulama profili oluşmadı." }
                            Repeater {
                                model: root.desktopProfilesModel
                                delegate: Rectangle {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    implicitHeight: dpRow.implicitHeight + 16
                                    radius: 10
                                    color: theme.surfaceAlt
                                    border.width: 1
                                    border.color: theme.borderSubtle
                                    ColumnLayout {
                                        id: dpRow
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 4
                                        RowLayout {
                                            Layout.fillWidth: true
                                            Text { Layout.fillWidth: true; text: String(modelData.app_label_tr || modelData.app_id) + " · " + String(modelData.action_label_tr || modelData.action_kind); color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                            Text {
                                                text: String(modelData.badge_tr || "Öğrenme devam ediyor")
                                                color: modelData.ready ? theme.accent : theme.warning
                                                font.pixelSize: 12
                                                font.weight: Font.DemiBold
                                                textFormat: Text.PlainText
                                            }
                                        }
                                        Text { Layout.fillWidth: true; text: String(modelData.summary_tr || ""); color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                        Text { visible: root.profilesTechExpanded; Layout.fillWidth: true; text: String(modelData.technical_details_tr || ""); color: theme.muted; font.family: "monospace"; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                    }
                                }
                            }
                        }
                    }

                    // Sistemin Normal Davranışı (Donanım Profilleri + Tekil Sıfırlama)
                    SurfaceCard {
                        Layout.fillWidth: true
                        Layout.alignment: Qt.AlignTop
                        implicitHeight: guardCol.implicitHeight + 34
                        ColumnLayout {
                            id: guardCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 17 }
                            spacing: 12
                            RowLayout {
                                Layout.fillWidth: true
                                Text { Layout.fillWidth: true; text: "Donanım ve Normal Davranış Profilleri"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                ActionButton {
                                    compact: true
                                    quiet: true
                                    text: "Tümünü Sıfırla"
                                    onClicked: root.requestConfirm("reset_guardian", "", "Tüm donanım profillerini sıfırla", "İş yüküne göre öğrenilmiş tüm normal sıcaklık ve kaynak aralıkları yedek alınarak sıfırlanacak.", true)
                                }
                            }
                            Text {
                                Layout.fillWidth: true
                                text: "Tamamen cihazınızda yerel hesaplanır. Kritik sıcaklık tavanları, güvenlik kuralları ve izinler asla gevşetilmez."
                                color: theme.muted
                                font.pixelSize: 12
                                wrapMode: Text.WordWrap
                                textFormat: Text.PlainText
                            }
                            EmptyState { visible: root.guardianProfilesModel.length === 0; Layout.fillWidth: true; glyph: "shield"; text: "Henüz normal davranış profili oluşmadı." }
                            Repeater {
                                model: root.guardianProfilesModel
                                delegate: Rectangle {
                                    required property var modelData
                                    Layout.fillWidth: true
                                    implicitHeight: gpRow.implicitHeight + 18
                                    radius: 10
                                    color: theme.surfaceAlt
                                    border.width: 1
                                    border.color: modelData.drift_flagged ? theme.warning : theme.borderSubtle
                                    ColumnLayout {
                                        id: gpRow
                                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                        spacing: 5
                                        Flow {
                                            Layout.fillWidth: true
                                            spacing: 8
                                            Text {
                                                width: Math.min(parent.width, Math.max(180, parent.width - 170))
                                                text: String(modelData.metric_label_tr || modelData.metric_key) + " · " + String(modelData.workload_label_tr || modelData.workload_mode)
                                                color: theme.text
                                                font.pixelSize: 13
                                                font.weight: Font.DemiBold
                                                wrapMode: Text.WordWrap
                                                textFormat: Text.PlainText
                                            }
                                            ActionButton {
                                                objectName: "resetSingleGuardianProfileBtn_" + String(modelData.workload_mode || "") + "_" + String(modelData.metric_key || "")
                                                compact: true
                                                quiet: true
                                                text: "Bu profili sıfırla"
                                                onClicked: root.requestConfirm(
                                                    "reset_single_guardian",
                                                    String(modelData.workload_mode || ""),
                                                    "Tekil donanım profilini sıfırla",
                                                    "«" + String(modelData.workload_label_tr || modelData.workload_mode) + " · " + String(modelData.metric_label_tr || modelData.metric_key) + "» profili yedek alınarak sıfırlanacak ve yeni ölçümlerle yeniden öğrenilecek.",
                                                    false,
                                                    String(modelData.metric_key || "")
                                                )
                                            }
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(modelData.normal_summary_tr || "Öğrenme devam ediyor")
                                            color: modelData.drift_flagged ? theme.warning : (modelData.ready ? theme.success : theme.textSecondary)
                                            font.pixelSize: 12
                                            font.weight: Font.DemiBold
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                        Text {
                                            Layout.fillWidth: true
                                            text: String(modelData.progress_tr || ("Ölçüm sayısı: " + String(modelData.sample_count || 0) + " · Son güncelleme: " + String(modelData.updated_tr || "")))
                                            color: theme.muted
                                            font.pixelSize: 12
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                        Text {
                                            visible: root.profilesTechExpanded
                                            Layout.fillWidth: true
                                            text: String(modelData.technical_details_tr || "")
                                            color: theme.muted
                                            font.family: "monospace"
                                            font.pixelSize: 12
                                            wrapMode: Text.WordWrap
                                            textFormat: Text.PlainText
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }

        // --- GELİŞMİŞ 2: GELİŞTİRME ÖNERİLERİ, OTONOM ARAŞTIRMA VE GÜVENLİK SINIRLARI ---
        UiScrollView {
            id: proposalsScroll
            Layout.fillWidth: true
            Layout.fillHeight: true
            contentWidth: availableWidth
            ColumnLayout {
                width: Math.max(0, proposalsScroll.availableWidth - 10)
                spacing: 12

                SurfaceCard {
                    Layout.fillWidth: true
                    implicitHeight: propNote.implicitHeight + 24
                    color: theme.surfaceAlt
                    border.color: theme.accentBorder
                    Text {
                        id: propNote
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                        text: "Güvenlik kuralı: İyileştirme önerileri önce yalıtılmış ortamda test edilir. Güvenlik kurallarına, izinlere veya sistem ayarlarına dokunan değişiklikler yapılmaz; onayladığınız her değişiklik tek tıkla geri alınabilir."
                        color: theme.textSecondary
                        font.pixelSize: 12
                        wrapMode: Text.WordWrap
                        textFormat: Text.PlainText
                    }
                }

                // Otonom Araştırma Durumu ve Ayarları
                SurfaceCard {
                    objectName: "autonomousResearchCard"
                    Layout.fillWidth: true
                    implicitHeight: resCol.implicitHeight + 30
                    ColumnLayout {
                        id: resCol
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 15 }
                        spacing: 10

                        Flow {
                            Layout.fillWidth: true
                            spacing: 10
                            ColumnLayout {
                                width: Math.min(parent.width, Math.max(220, parent.width - 170))
                                spacing: 2
                                Text { text: "Otonom Araştırma Durumu"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                Text {
                                    objectName: "researchQuotaSubtitle"
                                    Layout.fillWidth: true
                                    text: String(root.researchState.quota_label_tr || ("Kota koruması: en az %" + String(root.cfg.min_quota_reserve_pct || 25) + " abonelik kotası her zaman sizin için saklanır."))
                                    color: theme.muted
                                    font.pixelSize: 12
                                    wrapMode: Text.WordWrap
                                    textFormat: Text.PlainText
                                }
                            }
                            ActionButton {
                                objectName: "runResearchNowBtn"
                                compact: true
                                primary: true
                                glyph: "refresh"
                                enabled: Boolean(root.cfg.enabled) && !(lrn && lrn.researchBusy)
                                text: (lrn && lrn.researchBusy) ? "Araştırılıyor…" : "Şimdi Araştır"
                                onClicked: if (lrn) lrn.runResearchNow()
                            }
                        }

                        Text {
                            Layout.fillWidth: true
                            text: "Durum: " + String(root.researchState.current_state_tr || "Bekliyor")
                                + " · Sıradaki zaman: " + String(root.researchState.next_run_tr || "Otomatik zamanlama kapalı")
                            color: theme.textSecondary
                            font.pixelSize: 12
                            wrapMode: Text.WordWrap
                            textFormat: Text.PlainText
                        }

                        Flow {
                            Layout.fillWidth: true
                            spacing: 10
                            UiSwitch {
                                objectName: "switchSelfImprovement"
                                Layout.fillWidth: false
                                enabled: Boolean(root.cfg.enabled)
                                text: "Otonom geliştirme araştırması"
                                checked: Boolean(root.cfg.self_improvement_research)
                                onToggled: if (lrn) lrn.setSettingBool("self_improvement_research", checked)
                            }
                            UiCombo {
                                label: "Araştırma sıklığı"
                                objectName: "researchFrequencyCombo"
                                implicitWidth: 140
                                enabled: Boolean(root.cfg.enabled)
                                model: root.freqLabels
                                currentIndex: Math.max(0, root.freqKeys.indexOf(String(root.cfg.research_frequency || "weekly")))
                                onActivated: if (lrn) lrn.setSettingStr("research_frequency", root.freqKeys[currentIndex])
                            }
                        }
                    }
                }

                Text {
                    text: "Bekleyen ve Doğrulanmış Geliştirme Önerileri (" + root.proposalsModel.length + ")"
                    color: theme.text
                    font.pixelSize: 15
                    font.weight: Font.DemiBold
                    textFormat: Text.PlainText
                }

                EmptyState {
                    visible: root.proposalsModel.length === 0
                    Layout.fillWidth: true
                    glyph: "wrench"
                    text: "Bekleyen veya doğrulanmış geliştirme önerisi yok."
                }

                Repeater {
                    id: proposalsRepeater
                    objectName: "proposalsRepeater"
                    model: root.proposalsModel
                    delegate: SurfaceCard {
                        required property var modelData
                        Layout.fillWidth: true
                        implicitHeight: prCol.implicitHeight + 30
                        ColumnLayout {
                            id: prCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 15 }
                            spacing: 8
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 10
                                Text { Layout.fillWidth: true; text: String(modelData.title_tr || ""); color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                Rectangle {
                                    implicitWidth: prSt.implicitWidth + 14
                                    implicitHeight: 22
                                    radius: 9
                                    readonly property color t: root.statusTone(modelData.status)
                                    color: Qt.rgba(t.r, t.g, t.b, 0.16)
                                    border.width: 1
                                    border.color: Qt.rgba(t.r, t.g, t.b, 0.45)
                                    Text { id: prSt; anchors.centerIn: parent; text: String(modelData.status_tr || root.statusLabel(modelData.status)); color: parent.t; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                }
                            }
                            Text { Layout.fillWidth: true; text: "Ne bulundu: " + String(modelData.finding_tr || modelData.summary_tr || ""); color: theme.text; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                            Text { Layout.fillWidth: true; text: "Beklenen fayda: " + String(modelData.benefit_tr || ""); color: theme.accentSoft; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                            Text { Layout.fillWidth: true; text: "Risk ve güvenlik: " + String(modelData.risk_tr || ""); color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                            Flow {
                                Layout.fillWidth: true
                                spacing: 8
                                ActionButton {
                                    compact: true
                                    quiet: true
                                    text: root.expandedProposalId === modelData.id ? "Teknik ayrıntıyı gizle" : "Teknik ayrıntılar ve kod farkı"
                                    onClicked: root.expandedProposalId = (root.expandedProposalId === modelData.id ? "" : String(modelData.id || ""))
                                }
                                ActionButton {
                                    objectName: "applyProposalBtn_" + String(modelData.id || "")
                                    visible: modelData.status === "verified_awaiting_owner"
                                    compact: true
                                    accentFill: true
                                    consent: true
                                    text: "Onayla ve Uygula"
                                    onClicked: root.requestConfirm(
                                        "apply_proposal",
                                        String(modelData.id || ""),
                                        "Doğrulanmış iyileştirme önerisini uygula",
                                        "Bu öneri yalıtılmış ortam testlerinden geçti. Uygulamadan önce tek tıkla geri alma yedeği saklanacak.",
                                        false
                                    )
                                }
                                ActionButton {
                                    visible: modelData.status === "verified_awaiting_owner"
                                    compact: true
                                    quiet: true
                                    text: "Reddet"
                                    onClicked: if (lrn) lrn.actOnProposal(modelData.id, "reject")
                                }
                                ActionButton {
                                    visible: modelData.status === "applied"
                                    compact: true
                                    tone: "danger"
                                    text: "Önceki Sürüme Geri Dön"
                                    onClicked: root.requestConfirm("rollback_proposal", String(modelData.id || ""), "Öneriyi geri al", "Uygulanan değişiklik saklanan yedekle önceki sürüme döndürülecek.", true)
                                }
                            }
                            Rectangle {
                                visible: root.expandedProposalId === modelData.id
                                Layout.fillWidth: true
                                implicitHeight: prTechCol.implicitHeight + 18
                                clip: true
                                radius: 8
                                color: theme.codeBg
                                border.width: 1
                                border.color: theme.borderSubtle
                                ColumnLayout {
                                    id: prTechCol
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                                    spacing: 6
                                    Text { Layout.fillWidth: true; text: String(modelData.technical_details_tr || ""); color: theme.accentSoft; font.family: "monospace"; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                    Text { Layout.fillWidth: true; text: String(modelData.diff_text || "(kod farkı yok)"); color: theme.textSecondary; font.family: "monospace"; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                }
                            }
                        }
                    }
                }

                // Gerçek Araştırma Geçmişi
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Text {
                        Layout.fillWidth: true
                        text: "Gerçek Araştırma Geçmişi (" + root.researchRunsModel.length + ")"
                        color: theme.text
                        font.pixelSize: 15
                        font.weight: Font.DemiBold
                        textFormat: Text.PlainText
                    }
                    ActionButton {
                        objectName: "clearResearchRunsBtn"
                        visible: root.researchRunsModel.length > 0
                        compact: true
                        quiet: true
                        glyph: "trash"
                        text: "Geçmişi Temizle"
                        onClicked: root.requestConfirm("clear_research_history", "research", "Araştırma geçmişini temizle", "Gerçek araştırma geçmişi kayıtları silinecek; öğrenilen dersler korunur.", true)
                    }
                }

                Repeater {
                    objectName: "researchRunsRepeater"
                    model: root.researchRunsModel
                    delegate: SurfaceCard {
                        required property var modelData
                        Layout.fillWidth: true
                        implicitHeight: rRunCol.implicitHeight + 24
                        ColumnLayout {
                            id: rRunCol
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                            spacing: 5
                            Text { Layout.fillWidth: true; text: String(modelData.topic_title_tr || ""); color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                            Text { Layout.fillWidth: true; text: String(modelData.result_plain_tr || modelData.summary_tr || ""); color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                            Flow {
                                Layout.fillWidth: true
                                spacing: 8
                                Text { text: String(modelData.created_tr || ""); color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText }
                                ActionButton {
                                    objectName: "deleteResearchRunBtn_" + String(modelData.id || "")
                                    compact: true
                                    tone: "danger"
                                    text: "Sil"
                                    onClicked: root.requestConfirm("delete_research_run", String(modelData.id || ""), "Araştırma kaydını sil", "Bu araştırma kaydı geçmişten silinecek.", true)
                                }
                            }
                        }
                    }
                }

                // Değişmez güvenlik sınırları (açılır çekmece)
                SurfaceCard {
                    Layout.fillWidth: true
                    implicitHeight: techOverviewCol.implicitHeight + 26
                    color: theme.surfaceAlt
                    ColumnLayout {
                        id: techOverviewCol
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 13 }
                        spacing: 10
                        RowLayout {
                            Layout.fillWidth: true
                            Text { Layout.fillWidth: true; text: "Teknik ayrıntılar ve değişmez güvenlik sınırları"; color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                            ActionButton {
                                objectName: "overviewTechToggleBtn"
                                compact: true
                                quiet: true
                                text: root.overviewTechExpanded ? "Gizle" : "Göster"
                                onClicked: root.overviewTechExpanded = !root.overviewTechExpanded
                            }
                        }
                        GridLayout {
                            objectName: "overviewTechDrawer"
                            visible: root.overviewTechExpanded
                            Layout.fillWidth: true
                            columns: root.width >= 760 ? 2 : 1
                            columnSpacing: 12
                            rowSpacing: 12
                            KeyValueCard {
                                title: "Değişmez Güvenlik Sınırları"
                                glyph: "shield"
                                iconColor: theme.success
                                rows: [
                                    { label: "Güvenlik Anayasası", value: "Salt okunur · Değiştirilemez", highlight: true },
                                    { label: "Yetki / Onay Kapısı", value: "PermissionGate + fiziksel tıklama onayı" },
                                    { label: "Zehirlenme Koruması", value: "TR/EN tarama + Karantina + Dirilme Engeli" },
                                    { label: "Beceri Bütünlüğü", value: "0600 SKILL.md · SHA-256 + profil HMAC" }
                                ]
                            }
                            KeyValueCard {
                                title: "Depolama, Arama ve Kota Sınırları"
                                glyph: "chip"
                                iconColor: theme.accent
                                rows: [
                                    { label: "Ortak Bellek", value: "Codex ↔ Gemini ACP (ve gelecek sağlayıcılar)", highlight: true },
                                    { label: "Ücretli API", value: "Yasak (0 USD)" },
                                    { label: "Yerel Arama Motoru", value: "SQLite 0600 WAL · Çift FTS5 + Türkçe eşanlamlı" },
                                    { label: "Gözlem Durumu", value: String(root.obsSummary.status_tr || "Hazır · Yeterli örneklem birikince özetlenir") }
                                ]
                            }
                        }
                    }
                }
            }
        }
    }
}

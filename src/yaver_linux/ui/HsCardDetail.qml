import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Part of HealthSecurityPage; "root" and "theme" are that page's.
ColumnLayout {
    function toTop() { detailScroll.contentY = 0 }
    spacing: 12

    // Minimalist compact status strip (replaces oversized hero banner)
    RowLayout {
        Layout.fillWidth: true
        spacing: 8
        Rectangle {
            radius: 8; implicitHeight: 24; implicitWidth: dlgStRow.implicitWidth + 16
            color: Qt.rgba(cardDetailDialog.ink.r, cardDetailDialog.ink.g, cardDetailDialog.ink.b, 0.13)
            border.width: 1; border.color: Qt.rgba(cardDetailDialog.ink.r, cardDetailDialog.ink.g, cardDetailDialog.ink.b, 0.35)
            Row {
                id: dlgStRow; anchors.centerIn: parent; spacing: 6
                Rectangle { width: 7; height: 7; radius: 4; anchors.verticalCenter: parent.verticalCenter; color: cardDetailDialog.ink }
                Text {
                    text: String(cardDetailDialog.dataCard.status_tr || "—")
                    color: cardDetailDialog.ink; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText
                }
            }
        }
        Text {
            Layout.fillWidth: true
            text: String(cardDetailDialog.dataCard.subtitle || "")
            color: theme.textSecondary; font.pixelSize: 12; elide: Text.ElideRight; textFormat: Text.PlainText
        }
    }

    Flickable {
        id: detailScroll
        Layout.fillWidth: true
        Layout.preferredHeight: Math.min(Math.max(160, root.height - 190), dlgBody.implicitHeight + 12)
        contentWidth: width
        contentHeight: dlgBody.implicitHeight
        clip: true
        boundsBehavior: Flickable.StopAtBounds
        ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
        ColumnLayout {
            id: dlgBody
            width: parent.width - 10
            spacing: 12

            // Active issues scoped to this card (always structured with 5 questions)
            Repeater {
                model: root.cardIssues(root.selectedCard)
                delegate: IssueCard { required property var modelData; issue: modelData }
            }

            // ==== 1. THERMAL: 2x2 Component Cards (CPU, GPU, SSD, RAM) + Junction/Fan/Power + Optional Real History ====
            ColumnLayout {
                visible: cardDetailDialog.viewKind === "thermal"
                Layout.fillWidth: true
                spacing: 10

                GridLayout {
                    Layout.fillWidth: true
                    columns: width >= 460 ? 2 : 1
                    columnSpacing: 10; rowSpacing: 10
                    Repeater {
                        model: cardDetailDialog.viewData.tiles || []
                        delegate: Rectangle {
                            required property var modelData
                            readonly property color tInk: root.statusColor(modelData.status)
                            Layout.fillWidth: true; Layout.preferredWidth: 1
                            implicitHeight: thmTileCol.implicitHeight + 24
                            radius: 12; color: theme.surfaceAlt
                            border.width: 1
                            border.color: (modelData.status === "critical" || modelData.status === "attention")
                                ? Qt.rgba(tInk.r, tInk.g, tInk.b, 0.45) : theme.borderSubtle
                            ColumnLayout {
                                id: thmTileCol
                                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                                spacing: 6
                                RowLayout {
                                    Layout.fillWidth: true; spacing: 8
                                    LineIcon { width: 16; height: 16; kind: modelData.icon || "thermometer"; ink: tInk }
                                    Text { Layout.fillWidth: true; text: modelData.name || ""; color: theme.textSecondary; font.pixelSize: 12; font.weight: Font.Medium; textFormat: Text.PlainText }
                                    Text { text: modelData.status_tr || ""; color: tInk; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                }
                                Text {
                                    text: modelData.value || "—"
                                    color: theme.text; font.pixelSize: 22; font.weight: Font.DemiBold; textFormat: Text.PlainText
                                }
                            }
                        }
                    }
                }

                // Supplementary GPU Junction, Fan RPM, GPU Power rows
                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: thmExtraCol.implicitHeight + 20
                    radius: 10; color: theme.surface; border.width: 1; border.color: theme.borderSubtle
                    ColumnLayout {
                        id: thmExtraCol
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                        spacing: 6
                        Repeater {
                            model: cardDetailDialog.viewData.extra_rows || []
                            delegate: RowLayout {
                                required property var modelData
                                Layout.fillWidth: true
                                Text { Layout.fillWidth: true; text: modelData.label || ""; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                                Text { text: modelData.value || "—"; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                            }
                        }
                    }
                }

                // Optional real historical temperature graph (ONLY shown if >= 2 real persisted samples exist)
                RowLayout {
                    visible: (cardDetailDialog.viewData.history_cpu || []).length >= 2 || (cardDetailDialog.viewData.history_gpu || []).length >= 2
                    Layout.fillWidth: true
                    spacing: 10
                    ColumnLayout {
                        visible: (cardDetailDialog.viewData.history_cpu || []).length >= 2
                        Layout.fillWidth: true; spacing: 4
                        Text { text: "İşlemci sıcaklık geçmişi (°C)"; color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText }
                        MetricSparkline { Layout.fillWidth: true; implicitHeight: 46; samples: cardDetailDialog.viewData.history_cpu || []; strokeColor: theme.accent }
                    }
                    ColumnLayout {
                        visible: (cardDetailDialog.viewData.history_gpu || []).length >= 2
                        Layout.fillWidth: true; spacing: 4
                        Text { text: "GPU sıcaklık geçmişi (°C)"; color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText }
                        MetricSparkline { Layout.fillWidth: true; implicitHeight: 46; samples: cardDetailDialog.viewData.history_gpu || []; strokeColor: theme.info }
                    }
                }
            }

            // ==== 2. STABILITY: Clean metric rows + Active vs Resolved Crashes + Yaver Log Analysis ====
            ColumnLayout {
                visible: cardDetailDialog.viewKind === "stability"
                Layout.fillWidth: true
                spacing: 10

                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: stabRowsCol.implicitHeight + 20
                    radius: 10; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                    ColumnLayout {
                        id: stabRowsCol
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                        spacing: 7
                        Repeater {
                            model: cardDetailDialog.viewData.rows || []
                            delegate: RowLayout {
                                required property var modelData
                                Layout.fillWidth: true
                                Text { Layout.fillWidth: true; text: modelData.label || ""; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                                Text { text: modelData.value || "—"; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                            }
                        }
                    }
                }

                ColumnLayout {
                    visible: (cardDetailDialog.viewData.active_events || []).length > 0
                    Layout.fillWidth: true; spacing: 6
                    Text { text: "Aktif çökme olayları"; color: theme.warning; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                    Repeater {
                        model: cardDetailDialog.viewData.active_events || []
                        delegate: Rectangle {
                            required property var modelData
                            Layout.fillWidth: true; implicitHeight: evRowCol.implicitHeight + 16
                            radius: 10; color: theme.surface; border.width: 1; border.color: theme.border
                            ColumnLayout {
                                id: evRowCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                                spacing: 3
                                RowLayout {
                                    Layout.fillWidth: true
                                    Text { Layout.fillWidth: true; text: modelData.app || "Bilinmeyen uygulama"; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                    Text { text: (modelData.time_tr || "—") + " · " + (modelData.status_tr || "Aktif"); color: theme.warning; font.pixelSize: 12; textFormat: Text.PlainText }
                                }
                                Text { Layout.fillWidth: true; text: modelData.reason || "Neden bilinmiyor"; color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                            }
                        }
                    }
                }

                ColumnLayout {
                    visible: (cardDetailDialog.viewData.resolved_events || []).length > 0
                    Layout.fillWidth: true; spacing: 6
                    Text { text: "Geçmişte çözülmüş olaylar"; color: theme.muted; font.pixelSize: 12; font.weight: Font.Medium; textFormat: Text.PlainText }
                    Repeater {
                        model: cardDetailDialog.viewData.resolved_events || []
                        delegate: RowLayout {
                            required property var modelData
                            Layout.fillWidth: true; spacing: 8
                            Text { text: "• " + (modelData.app || ""); color: theme.textSecondary; font.pixelSize: 12; font.weight: Font.Medium; textFormat: Text.PlainText }
                            Text { Layout.fillWidth: true; text: modelData.reason || "Çözüldü"; color: theme.muted; font.pixelSize: 12; elide: Text.ElideRight; textFormat: Text.PlainText }
                            Text { text: modelData.time_tr || ""; color: theme.subtle; font.pixelSize: 12; textFormat: Text.PlainText }
                        }
                    }
                }
            }

            // ==== 3. STORAGE: Disk info + Single Fullness Bar + Separated SSD Wear vs SMART ====
            ColumnLayout {
                visible: cardDetailDialog.viewKind === "storage"
                Layout.fillWidth: true
                spacing: 10

                Rectangle {
                    Layout.fillWidth: true
                    implicitHeight: stoMainCol.implicitHeight + 24
                    radius: 12; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                    ColumnLayout {
                        id: stoMainCol
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                        spacing: 8
                        RowLayout {
                            Layout.fillWidth: true; spacing: 8
                            LineIcon { width: 18; height: 18; kind: "disk"; ink: cardDetailDialog.ink }
                            Text { Layout.fillWidth: true; text: cardDetailDialog.viewData.disk_name || "Ana Disk"; color: theme.text; font.pixelSize: 15; font.weight: Font.DemiBold; elide: Text.ElideRight; textFormat: Text.PlainText }
                            Text { text: cardDetailDialog.viewData.capacity_tr || ""; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                        }
                        // Single meaningful usage bar ONLY for disk fullness
                        ColumnLayout {
                            visible: typeof cardDetailDialog.viewData.disk_percent === "number"
                            Layout.fillWidth: true; spacing: 4
                            RowLayout {
                                Layout.fillWidth: true
                                Text { Layout.fillWidth: true; text: cardDetailDialog.viewData.used_free_tr || ""; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                                Text {
                                    readonly property real pct: Number(cardDetailDialog.viewData.disk_percent || 0)
                                    text: "%" + pct.toFixed(1)
                                    color: pct >= 90 ? theme.danger : (pct >= 80 ? theme.warning : theme.text)
                                    font.pixelSize: 13; font.weight: Font.DemiBold; textFormat: Text.PlainText
                                }
                            }
                            Rectangle {
                                Layout.fillWidth: true; implicitHeight: 8; radius: 4; color: theme.border
                                Rectangle {
                                    readonly property real pct: Math.max(0, Math.min(100, Number(cardDetailDialog.viewData.disk_percent || 0)))
                                    height: parent.height; radius: 4
                                    width: parent.width * (pct / 100.0)
                                    color: pct >= 90 ? theme.danger : (pct >= 80 ? theme.warning : theme.accent)
                                }
                            }
                        }
                        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: theme.borderSubtle }
                        RowLayout {
                            Layout.fillWidth: true
                            Text { Layout.fillWidth: true; text: cardDetailDialog.viewData.status_label_tr || "SMART sağlık durumu"; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                            Text { text: cardDetailDialog.viewData.smart_status_tr || "—"; color: cardDetailDialog.ink; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            Text { Layout.fillWidth: true; text: "Disk sıcaklığı"; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                            Text { text: cardDetailDialog.viewData.temp_tr || "Ölçülemedi"; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                        }
                        RowLayout {
                            visible: cardDetailDialog.viewData.wear_label_tr !== ""
                            Layout.fillWidth: true
                            Text { Layout.fillWidth: true; text: cardDetailDialog.viewData.wear_label_tr || "Aşınma sayacı"; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                            Text { Layout.maximumWidth: 380; horizontalAlignment: Text.AlignRight; wrapMode: Text.WordWrap; text: cardDetailDialog.viewData.wear_tr || "Ölçülemedi"; color: theme.text; font.pixelSize: 12; textFormat: Text.PlainText }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            Text { Layout.fillWidth: true; text: cardDetailDialog.viewData.spare_label_tr || "Medya hatası / Yedek blok"; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                            Text { text: (cardDetailDialog.viewData.media_errors_tr ? cardDetailDialog.viewData.media_errors_tr + " · " : "") + (cardDetailDialog.viewData.spare_tr || "—"); color: theme.text; font.pixelSize: 12; textFormat: Text.PlainText }
                        }
                    }
                }
            }

            // ==== 4. PERFORMANCE: CPU/GPU/RAM/Disk Compact Tiles + Top Apps + Real History ====
            ColumnLayout {
                visible: cardDetailDialog.viewKind === "performance"
                Layout.fillWidth: true
                spacing: 10

                GridLayout {
                    Layout.fillWidth: true
                    columns: width >= 460 ? 4 : 2
                    columnSpacing: 8; rowSpacing: 8
                    Repeater {
                        model: cardDetailDialog.viewData.metrics || []
                        delegate: Rectangle {
                            required property var modelData
                            Layout.fillWidth: true; Layout.preferredWidth: 1
                            implicitHeight: perfTileCol.implicitHeight + 20
                            radius: 10; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                            ColumnLayout {
                                id: perfTileCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                spacing: 4
                                RowLayout {
                                    spacing: 6
                                    LineIcon { width: 14; height: 14; kind: modelData.icon || "gauge"; ink: theme.accent }
                                    Text { text: modelData.name || ""; color: theme.textSecondary; font.pixelSize: 12; font.weight: Font.Medium; textFormat: Text.PlainText }
                                }
                                Text { text: modelData.value || "—"; color: theme.text; font.pixelSize: 22; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                Text { text: modelData.sub || ""; color: theme.muted; font.pixelSize: 12; elide: Text.ElideRight; Layout.fillWidth: true; textFormat: Text.PlainText }
                            }
                        }
                    }
                }

                RowLayout {
                    visible: (cardDetailDialog.viewData.history_cpu || []).length >= 2 || (cardDetailDialog.viewData.history_ram || []).length >= 2
                    Layout.fillWidth: true; spacing: 10
                    ColumnLayout {
                        visible: (cardDetailDialog.viewData.history_cpu || []).length >= 2
                        Layout.fillWidth: true; spacing: 4
                        Text { text: "İşlemci kullanım geçmişi (%)"; color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText }
                        MetricSparkline { Layout.fillWidth: true; implicitHeight: 44; samples: cardDetailDialog.viewData.history_cpu || []; strokeColor: theme.accent }
                    }
                    ColumnLayout {
                        visible: (cardDetailDialog.viewData.history_ram || []).length >= 2
                        Layout.fillWidth: true; spacing: 4
                        Text { text: "Bellek kullanım geçmişi (%)"; color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText }
                        MetricSparkline { Layout.fillWidth: true; implicitHeight: 44; samples: cardDetailDialog.viewData.history_ram || []; strokeColor: theme.info }
                    }
                }

                Rectangle {
                    visible: (cardDetailDialog.viewData.top_processes || []).length > 0
                    Layout.fillWidth: true; implicitHeight: topProcCol.implicitHeight + 20
                    radius: 10; color: theme.surface; border.width: 1; border.color: theme.borderSubtle
                    ColumnLayout {
                        id: topProcCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                                spacing: 6
                        Text { text: "En fazla kaynak kullanan uygulamalar"; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                        Repeater {
                            model: cardDetailDialog.viewData.top_processes || []
                            delegate: RowLayout {
                                required property var modelData
                                Layout.fillWidth: true; spacing: 8
                                Text { Layout.fillWidth: true; text: modelData.name || ""; color: theme.textSecondary; font.pixelSize: 12; elide: Text.ElideRight; textFormat: Text.PlainText }
                                Text { visible: Number(modelData.cpu_pct || 0) > 0; text: "CPU %" + Number(modelData.cpu_pct || 0).toFixed(1); color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText }
                                Text { Layout.preferredWidth: 82; horizontalAlignment: Text.AlignRight; text: Number(modelData.ram_mib || 0).toFixed(0) + " MiB"; color: theme.text; font.pixelSize: 12; font.weight: Font.Medium; textFormat: Text.PlainText }
                            }
                        }
                    }
                }
            }

            // ==== 5. REALTIME PROTECTION: Plain Summary + 4 Module Rows + 3 Plain Numeric Summary Tiles ====
            ColumnLayout {
                visible: cardDetailDialog.viewKind === "realtime"
                Layout.fillWidth: true
                spacing: 10

                Rectangle {
                    Layout.fillWidth: true; implicitHeight: rtIntroCol.implicitHeight + 16
                    radius: 10; color: theme.surface; border.width: 1; border.color: theme.borderSubtle
                    ColumnLayout {
                        id: rtIntroCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                        spacing: 3
                        Text {
                            Layout.fillWidth: true
                            text: "Gerçek zamanlı koruma nasıl çalışır?"
                            color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText
                        }
                        Text {
                            Layout.fillWidth: true
                            text: "Parola kasalarınıza, sistem başlangıç dosyalarına ve isteğe bağlı anlık antivirüs açıksa yeni indirilen dosyalara erişimleri izler. Parola veya kişisel dosya içeriği asla okunmaz."
                            color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                    }
                }

                Rectangle {
                    Layout.fillWidth: true; implicitHeight: rtModCol.implicitHeight + 20
                    radius: 12; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                    ColumnLayout {
                        id: rtModCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                        spacing: 8
                        Repeater {
                            model: cardDetailDialog.viewData.modules || []
                            delegate: RowLayout {
                                required property var modelData
                                readonly property color mInk: modelData.status === "ok" ? theme.success : (modelData.status === "partial" ? theme.warning : theme.muted)
                                Layout.fillWidth: true; spacing: 10
                                LineIcon { width: 16; height: 16; kind: modelData.icon || "shield"; ink: mInk }
                                ColumnLayout {
                                    Layout.fillWidth: true; spacing: 2
                                    Text { text: modelData.name || ""; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                    Text { Layout.fillWidth: true; text: modelData.note || ""; color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                                }
                                Rectangle {
                                    radius: 7; implicitHeight: 22; implicitWidth: rtPillTxt.implicitWidth + 14
                                    color: Qt.rgba(mInk.r, mInk.g, mInk.b, 0.13)
                                    border.width: 1; border.color: Qt.rgba(mInk.r, mInk.g, mInk.b, 0.35)
                                    Text { id: rtPillTxt; anchors.centerIn: parent; text: modelData.status_tr || ""; color: mInk; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                }
                            }
                        }
                    }
                }

                GridLayout {
                    Layout.fillWidth: true; columns: 3; columnSpacing: 8
                    Repeater {
                        model: cardDetailDialog.viewData.counters || []
                        delegate: Rectangle {
                            required property var modelData
                            Layout.fillWidth: true; Layout.preferredWidth: 1; implicitHeight: rtCntCol.implicitHeight + 18
                            radius: 10; color: theme.surface; border.width: 1; border.color: theme.borderSubtle
                            ColumnLayout {
                                id: rtCntCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                                spacing: 3
                                Text { text: modelData.label || ""; color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText }
                                Text { text: modelData.value || "0"; color: theme.text; font.pixelSize: 18; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                            }
                        }
                    }
                }
            }

            // ==== 6. PRIVACY & PASSWORD PROTECTION: Monitored Vaults & Browser Profiles (Plain Turkish) ====
            ColumnLayout {
                visible: cardDetailDialog.viewKind === "privacy"
                Layout.fillWidth: true
                spacing: 10

                Rectangle {
                    Layout.fillWidth: true; implicitHeight: privListCol.implicitHeight + 20
                    radius: 12; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                    ColumnLayout {
                        id: privListCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                        spacing: 8
                        Text {
                            text: "İzlenen parola ve anahtar depoları (" + Number(cardDetailDialog.viewData.vault_count || 0) + ")"
                            color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText
                        }
                        Repeater {
                            model: cardDetailDialog.viewData.vaults || []
                            delegate: RowLayout {
                                required property var modelData
                                Layout.fillWidth: true; spacing: 8
                                LineIcon { width: 14; height: 14; kind: "lock"; ink: theme.success }
                                Text { Layout.fillWidth: true; text: modelData.label_tr || modelData.tag || ""; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                                Text { text: "İzleniyor"; color: theme.success; font.pixelSize: 12; textFormat: Text.PlainText }
                            }
                        }
                        Text {
                            visible: (cardDetailDialog.viewData.vaults || []).length === 0
                            text: "KWallet, SSH, GnuPG ve sistem anahtarlığı dizinleri otomatik izlenir."
                            color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                        Rectangle { Layout.fillWidth: true; implicitHeight: 1; color: theme.borderSubtle }
                        Text {
                            text: "İzlenen tarayıcı profilleri (" + Number(cardDetailDialog.viewData.browser_count || 0) + ")"
                            color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText
                        }
                        Repeater {
                            model: cardDetailDialog.viewData.browsers || []
                            delegate: RowLayout {
                                required property var modelData
                                Layout.fillWidth: true; spacing: 8
                                LineIcon { width: 14; height: 14; kind: "globe"; ink: theme.info }
                                Text { Layout.fillWidth: true; text: (modelData.label_tr || modelData.tag || "") + (modelData.profile ? " · " + modelData.profile : ""); color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                                Text { text: "İzleniyor"; color: theme.success; font.pixelSize: 12; textFormat: Text.PlainText }
                            }
                        }
                        Text {
                            visible: (cardDetailDialog.viewData.browsers || []).length === 0
                            text: "Kurulu Brave, Firefox ve Chromium profilleri otomatik izlenir."
                            color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                    }
                }

                Rectangle {
                    Layout.fillWidth: true; implicitHeight: privNoteCol.implicitHeight + 18
                    radius: 10; color: theme.surface; border.width: 1; border.color: theme.borderSubtle
                    ColumnLayout {
                        id: privNoteCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                        spacing: 4
                        Text { Layout.fillWidth: true; text: cardDetailDialog.viewData.monitoring_note || "Parola ve çerez içeriği hiçbir koşulda okunmaz; yalnızca hangi uygulamanın eriştiği izlenir."; color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                        Text { Layout.fillWidth: true; visible: Boolean(cardDetailDialog.viewData.identity_mode); text: cardDetailDialog.viewData.identity_mode || ""; color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                    }
                }
            }

            // ==== 7. NETWORK SECURITY: Plain Explanation + Open Ports with Collapsible Technical Details ====
            ColumnLayout {
                visible: cardDetailDialog.viewKind === "network"
                Layout.fillWidth: true
                spacing: 10

                Rectangle {
                    Layout.fillWidth: true; implicitHeight: netIntroTxt.implicitHeight + 16
                    radius: 10; color: theme.surface; border.width: 1; border.color: theme.borderSubtle
                    Text {
                        id: netIntroTxt
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                        text: "Yerel dinleyiciler bilgisayarınızın olağan çalışmasıdır ve tehdit sayılmaz. Kırmızı renk yalnızca doğrulanmış şüpheli bağlantılarda, amber renk ise incelenmesi gereken kayıtlarda kullanılır."
                        color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                }

                Rectangle {
                    Layout.fillWidth: true; implicitHeight: netCol.implicitHeight + 20
                    radius: 12; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                    ColumnLayout {
                        id: netCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                        spacing: 8
                        RowLayout {
                            Layout.fillWidth: true
                            Text { Layout.fillWidth: true; text: "Ağ bağlantıları ve açık portlar"; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                            Text { text: "Toplam yerel dinleyici: " + Number(cardDetailDialog.viewData.total_listeners || 0); color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText }
                        }
                        Text {
                            visible: (cardDetailDialog.viewData.ports || []).length === 0
                            text: "Dışa açık dinleyen bağlantı noktası yok. Yerel bağlantılar normaldir."
                            color: theme.success; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                        Repeater {
                            model: cardDetailDialog.viewData.ports || []
                            delegate: Rectangle {
                                id: portCard
                                required property var modelData
                                property bool techOpen: false
                                readonly property string pTier: modelData.status === "critical" ? "critical" : (modelData.status === "attention" ? "attention" : "clean")
                                readonly property color pInk: root.tierColor(portCard.pTier)
                                Layout.fillWidth: true
                                implicitHeight: pRowCol.implicitHeight + 14
                                radius: 9
                                color: theme.surface
                                border.width: 1
                                border.color: portCard.pTier === "critical" ? theme.dangerBorder : theme.borderSubtle
                                ColumnLayout {
                                    id: pRowCol
                                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 7 }
                                    spacing: 6
                                    RowLayout {
                                        Layout.fillWidth: true; spacing: 8
                                        Rectangle { width: 7; height: 7; radius: 4; color: portCard.pInk }
                                        Text { Layout.fillWidth: true; text: (modelData.app || "Bilinmeyen uygulama") + " — " + (modelData.status_tr || ""); color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; elide: Text.ElideRight; textFormat: Text.PlainText }
                                        Rectangle {
                                            radius: 7; implicitHeight: 20; implicitWidth: pStTxt.implicitWidth + 10
                                            color: Qt.rgba(portCard.pInk.r, portCard.pInk.g, portCard.pInk.b, 0.14)
                                            border.width: 1; border.color: Qt.rgba(portCard.pInk.r, portCard.pInk.g, portCard.pInk.b, 0.38)
                                            Text { id: pStTxt; anchors.centerIn: parent; text: root.tierLabel(portCard.pTier); color: portCard.pInk; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                        }
                                    }
                                    SimpleFindingBody {
                                        visible: portCard.pTier !== "clean"
                                        affectsSummary: String(modelData.scope || "").indexOf("Dışa") >= 0
                                            ? ("«" + (modelData.app || "Bir uygulama") + "» aynı ağdaki diğer cihazlardan erişilebilen bir bağlantı noktası dinliyor.")
                                            : ("«" + (modelData.app || "Bir uygulama") + "» yalnızca bu bilgisayar içinden erişilebilen bir bağlantı noktası dinliyor.")
                                        whatToDo: "Bu uygulamayı kendiniz başlattıysanız sorun yoktur; tanımıyorsanız Yaver ile inceleyin."
                                    }
                                    ActionButton {
                                        compact: true; quiet: true
                                        text: portCard.techOpen ? "Teknik ayrıntılar ▴" : "Teknik ayrıntılar ▾"
                                        onClicked: portCard.techOpen = !portCard.techOpen
                                    }
                                    Text {
                                        visible: portCard.techOpen
                                        Layout.fillWidth: true
                                        text: "Port: " + String(modelData.port || "—") + " · Kapsam: " + String(modelData.scope || "—") + " · Uygulama: " + String(modelData.app || "—")
                                        color: theme.muted; font.pixelSize: 12; font.family: "monospace"; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                                    }
                                }
                            }
                        }
                    }
                }
            }

            // ==== 8. VULNERABILITIES: 5-Question Active vs Standby Kernel (Amber) + Python 1/79 + Unverified (Neutral/Blue) ====
            ColumnLayout {
                id: vulnSection
                objectName: "guardianVulnerabilitiesView"
                visible: cardDetailDialog.viewKind === "vulnerabilities"
                Layout.fillWidth: true
                spacing: 12
                readonly property var pyDeps: root.findPythonDeps(cardDetailDialog.viewData.extended_coverage) || root.pythonDepsSummary
                readonly property int pyTotal: pyDeps ? Number(pyDeps.total_count || pyDeps.count || 0) : 0
                readonly property int pyAffected: pyDeps ? Number(pyDeps.affected_count || 0) : 0
                readonly property int pyClean: pyDeps ? Number(pyDeps.clean_count !== undefined ? pyDeps.clean_count : Math.max(0, pyTotal - pyAffected)) : 0
                readonly property var pyItems: pyDeps ? (pyDeps.items_preview || []) : []
                readonly property var standbyList: cardDetailDialog.viewData.standby_kernel_vulnerabilities || []
                readonly property var needsReviewList: {
                    var raw = cardDetailDialog.viewData.needs_review || []
                    var out = []
                    for (var i = 0; i < raw.length; i++) {
                        if (raw[i] && String(raw[i].impact_scope || "") !== "standby_kernel") out.push(raw[i])
                    }
                    return out
                }
                readonly property string activeKernelStr: {
                    var pkg = String(cardDetailDialog.viewData.running_kernel_package || "")
                    var rel = String(cardDetailDialog.viewData.running_kernel_release || "")
                    if (pkg && rel) return pkg + " (" + rel + ")"
                    return pkg || rel || root.runningKernelText()
                }

                // Active running kernel banner (clearly distinguishes running kernel from standby LTS kernel)
                Rectangle {
                    objectName: "guardianRunningKernelBanner"
                    visible: vulnSection.activeKernelStr !== ""
                    Layout.fillWidth: true; implicitHeight: rkRow.implicitHeight + 14
                    radius: 10; color: theme.surfaceAlt
                    border.width: 1; border.color: Qt.rgba(theme.success.r, theme.success.g, theme.success.b, 0.35)
                    RowLayout {
                        id: rkRow
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 7 }
                        spacing: 8
                        Rectangle { width: 8; height: 8; radius: 4; color: theme.success }
                        Text {
                            Layout.fillWidth: true
                            text: "Şu an çalışan aktif çekirdek: " + vulnSection.activeKernelStr
                            color: theme.text; font.pixelSize: 12; font.weight: Font.Medium
                            wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                    }
                }

                // Summary tiles: Tracked (clean/neutral) + Unverified (neutral/blue) + Python (clean/amber)
                GridLayout {
                    Layout.fillWidth: true
                    columns: vulnSection.pyTotal > 0 ? 3 : 2
                    columnSpacing: 10; rowSpacing: 8
                    Rectangle {
                        Layout.fillWidth: true; Layout.preferredWidth: 1; implicitHeight: vTrkCol.implicitHeight + 18
                        radius: 10; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                        ColumnLayout {
                            id: vTrkCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                            spacing: 3
                            Text { text: "Denetlenen sistem paketi"; color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                            Text { text: cardDetailDialog.viewData.tracked_count !== null && cardDetailDialog.viewData.tracked_count !== undefined ? String(cardDetailDialog.viewData.tracked_count) : "Ölçülemedi"; color: theme.text; font.pixelSize: 18; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                        }
                    }
                    Rectangle {
                        Layout.fillWidth: true; Layout.preferredWidth: 1; implicitHeight: vUntCol.implicitHeight + 18
                        radius: 10; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                        ColumnLayout {
                            id: vUntCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                            spacing: 3
                            Text { Layout.fillWidth: true; text: "Doğrulanamayan paket"; color: theme.muted; font.pixelSize: 12; elide: Text.ElideRight; textFormat: Text.PlainText }
                            Text { text: cardDetailDialog.viewData.untracked_count !== null && cardDetailDialog.viewData.untracked_count !== undefined ? String(cardDetailDialog.viewData.untracked_count) : "—"; color: theme.textSecondary; font.pixelSize: 18; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                        }
                    }
                    Rectangle {
                        visible: vulnSection.pyTotal > 0
                        Layout.fillWidth: true; Layout.preferredWidth: 1; implicitHeight: vPyCol.implicitHeight + 18
                        radius: 10; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                        ColumnLayout {
                            id: vPyCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                            spacing: 3
                            Text { text: "Python bağımlılıkları"; color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                            Text {
                                objectName: "guardianPythonDepsSummaryValue"
                                text: vulnSection.pyAffected > 0
                                    ? (vulnSection.pyAffected + " / " + vulnSection.pyTotal + " etkilendi")
                                    : (vulnSection.pyTotal + " / " + vulnSection.pyTotal + " temiz")
                                color: vulnSection.pyAffected > 0 ? theme.warning : theme.success
                                font.pixelSize: 18; font.weight: Font.DemiBold; textFormat: Text.PlainText
                            }
                            Text {
                                text: vulnSection.pyClean + " paket temiz"
                                color: theme.success; font.pixelSize: 12; textFormat: Text.PlainText
                            }
                        }
                    }
                }

                // 1) Active system verified vulnerabilities
                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Text {
                        text: "Doğrulanmış Güvenlik Açıkları (Aktif Sistem)"
                        color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold; textFormat: Text.PlainText
                    }
                    Rectangle {
                        visible: (cardDetailDialog.viewData.matched || []).length === 0
                        Layout.fillWidth: true; implicitHeight: noMatchTxt.implicitHeight + 16
                        radius: 10; color: theme.surface; border.width: 1; border.color: Qt.rgba(theme.success.r, theme.success.g, theme.success.b, 0.35)
                        Text {
                            id: noMatchTxt; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                            text: "Aktif sistem paketlerinde bilinen güvenlik açığı bulunamadı."
                            color: theme.success; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                    }
                    Repeater {
                        model: cardDetailDialog.viewData.matched || []
                        delegate: VulnerabilityPlainCard {
                            required property var modelData
                            itemData: modelData
                        }
                    }
                }

                // 2) Python dependencies split (e.g. 79 paketten 1'i etkilendi, 78'inde bilinen açık yok)
                ColumnLayout {
                    objectName: "guardianPythonDepsSection"
                    visible: vulnSection.pyTotal > 0
                    Layout.fillWidth: true
                    spacing: 8
                    Text {
                        objectName: "guardianPythonDepsHeader"
                        Layout.fillWidth: true
                        text: "Python Bağımlılıkları: " + vulnSection.pyTotal + " paketten " + vulnSection.pyAffected + "'i etkilendi (" + vulnSection.pyClean + " tanesinde bilinen açık kaydı yok)"
                        color: vulnSection.pyAffected > 0 ? theme.warning : theme.success
                        font.pixelSize: 13; font.weight: Font.DemiBold
                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                    Repeater {
                        model: vulnSection.pyItems
                        delegate: VulnerabilityPlainCard {
                            required property var modelData
                            readonly property var sc: (modelData && modelData.simple_card) ? modelData.simple_card : ({})
                            readonly property string pName: String(modelData.pacman_package || modelData.name || "Python paketi")
                            readonly property bool hasFix: Boolean(modelData.fix_available)
                            subtitleTag: "Python paketi"
                            forcedTier: String(sc.severity_tier || (String(modelData.severity || "").toLowerCase() === "critical" ? "critical" : "attention"))
                            itemData: ({
                                card_key: String(sc.card_key || ("python:" + String(modelData.name || ""))),
                                short_title: String(sc.short_title || modelData.short_title || ((modelData.name || pName) + " — Python güvenlik açığı")),
                                severity_label: String(sc.severity_label || modelData.severity_label || ""),
                                severity_tier: String(sc.severity_tier || modelData.severity_tier || (String(modelData.severity || "").toLowerCase() === "critical" ? "critical" : "attention")),
                                verification_status: String(sc.verification_status || modelData.verification_status || "verified_affected"),
                                verification_label_tr: String(sc.verification_label_tr || modelData.verification_label_tr || "Doğrulanmış açık"),
                                package: String(modelData.name || ""),
                                pacman_package: String(modelData.pacman_package || ""),
                                managed_by: String(modelData.managed_by || "pacman"),
                                installed: String(modelData.version || ""),
                                fixed: String(modelData.fixed_version || ""),
                                fix_available: hasFix,
                                upstream_fix_commit: String(modelData.upstream_fix_commit || ""),
                                cve_aliases: modelData.cve_aliases || [],
                                issues: modelData.issues || [],
                                source: "OSV PyPI",
                                plain_what: String(modelData.plain_what || ("Python bağımlılığı «" + String(modelData.name || pName) + "» için doğrulanmış güvenlik kaydı bulundu.")),
                                plain_affects_me: String(modelData.plain_affects_me || sc.affects_summary_tr || ("Bu paket bilgisayarında kurulu. Güvenlik kaydı mevcut" + (hasFix ? " ve düzeltme yayımlanmış." : " ancak henüz doğrulanmış bir düzeltme yayımlanmamış."))).replace(/`/g, ""),
                                plain_risk: String(modelData.plain_risk || modelData.plain_severity || sc.severity_label || ""),
                                urgency_reason_tr: String(sc.urgency_reason_tr || modelData.urgency_reason_tr || ""),
                                affects_summary_tr: String(sc.affects_summary_tr || modelData.affects_summary_tr || modelData.plain_affects_me || ("Bu paket bilgisayarında kurulu. Güvenlik kaydı mevcut" + (hasFix ? " ve düzeltme yayımlanmış." : " ancak henüz doğrulanmış bir düzeltme yayımlanmamış."))).replace(/`/g, ""),
                                what_to_do_tr: String(sc.what_to_do_tr || modelData.what_to_do_tr || modelData.plain_how_to_fix || modelData.remediation_tr || (String(modelData.managed_by || "") === "pacman"
                                    ? "Şimdilik güncellemeyi bekle. Muhafız düzeltme yayımlandığında sana haber verecek."
                                    : (pName + " paketini sanal ortamda güvenli sürüme güncelleyin."))).replace(/`/g, ""),
                                primary_action: String(sc.primary_action || modelData.primary_action || (hasFix ? "update" : (modelData.upstream_fix_commit ? "follow_fix" : "wait_security_update"))),
                                primary_action_short_tr: String(sc.primary_action_short_tr || modelData.primary_action_short_tr || ""),
                                primary_action_label_tr: String(sc.primary_action_label_tr || modelData.primary_action_label_tr || (hasFix ? "Güncellemeyi önizle" : "Güncellemeyi takip et")),
                                recommended_action: String(sc.recommended_action || (hasFix ? "update_system" : "wait_security_update")),
                                removal_impact: sc.removal_impact || modelData.removal_impact || null,
                                simple_card: sc
                            })
                        }
                    }
                }

                // 3) Standby kernel vulnerabilities (ALWAYS AMBER — NEVER RED!)
                ColumnLayout {
                    objectName: "guardianStandbyKernelSection"
                    visible: vulnSection.standbyList.length > 0
                    Layout.fillWidth: true
                    spacing: 8
                    Text {
                        Layout.fillWidth: true
                        text: "Çalışmayan Yedek Çekirdek Kayıtları (Şu an aktif değil)"
                        color: theme.warning; font.pixelSize: 13; font.weight: Font.DemiBold
                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                    Text {
                        Layout.fillWidth: true
                        text: "Bu kayıtlar şu an bilgisayarınızda çalışmayan yedek çekirdeğe (ör. LTS) aittir; yalnızca açılışta bu çekirdeği seçerseniz etkili olur."
                        color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                    Repeater {
                        model: vulnSection.standbyList
                        delegate: VulnerabilityPlainCard {
                            required property var modelData
                            forcedTier: "attention"
                            subtitleTag: "Yedek çekirdek · Aktif değil"
                            itemData: modelData
                        }
                    }
                }

                // 4) Needs review / uncertain CVE records (AMBER)
                ColumnLayout {
                    objectName: "guardianNeedsReviewVulnsSection"
                    visible: vulnSection.needsReviewList.length > 0
                    Layout.fillWidth: true
                    spacing: 8
                    Text {
                        Layout.fillWidth: true
                        text: "İncelenmesi Gereken Kayıtlar (Kesinleşmemiş)"
                        color: theme.warning; font.pixelSize: 13; font.weight: Font.DemiBold
                        wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                    Repeater {
                        model: vulnSection.needsReviewList
                        delegate: VulnerabilityPlainCard {
                            required property var modelData
                            forcedTier: "attention"
                            subtitleTag: "İncelenmeli"
                            itemData: modelData
                        }
                    }
                }

                // 5) Unverified / Out-of-scope packages honest boundary note (NEUTRAL)
                Rectangle {
                    visible: Boolean(cardDetailDialog.viewData.partial_note)
                    Layout.fillWidth: true; implicitHeight: vPartCol.implicitHeight + 16
                    radius: 10; color: theme.surface; border.width: 1; border.color: theme.border
                    ColumnLayout {
                        id: vPartCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                        spacing: 4
                        Text {
                            text: "Doğrulanamayan Paketler ve Kapsam Sınırı"
                            color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText
                        }
                        Text {
                            Layout.fillWidth: true
                            text: cardDetailDialog.viewData.partial_note || ""
                            color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                    }
                }

                Rectangle {
                    visible: Boolean(cardDetailDialog.viewData.extended_coverage && (cardDetailDialog.viewData.extended_coverage.categories || []).length > 0)
                    Layout.fillWidth: true
                    implicitHeight: dlgExtCol.implicitHeight + 18
                    radius: 10; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                    ColumnLayout {
                        id: dlgExtCol
                        anchors { left: parent.left; right: parent.right; top: parent.top; margins: 9 }
                        spacing: 6
                        Text {
                            text: "Ek Güvenlik Kapsamı (Python, AUR, Flatpak, AppImage, Yerel Araçlar)"
                            color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText
                        }
                        Repeater {
                            model: (cardDetailDialog.viewData.extended_coverage && cardDetailDialog.viewData.extended_coverage.categories) || []
                            delegate: RowLayout {
                                required property var modelData
                                readonly property color cTone: root.extStatusColor(modelData.status)
                                Layout.fillWidth: true; spacing: 8
                                Rectangle { width: 7; height: 7; radius: 4; color: cTone }
                                Text { Layout.fillWidth: true; text: modelData.title_tr || ""; color: theme.textSecondary; font.pixelSize: 12; textFormat: Text.PlainText }
                                Text { text: modelData.badge_tr || ""; color: cTone; font.pixelSize: 12; font.weight: Font.Medium; textFormat: Text.PlainText }
                            }
                        }
                    }
                }
            }

            // ==== 9. GENERIC COMPACT ROWS (Hardware Errors, Services, Suspicious Apps, Integrity) ====
            Rectangle {
                visible: cardDetailDialog.viewKind === "rows"
                Layout.fillWidth: true
                implicitHeight: genRowsCol.implicitHeight + 20
                radius: 10; color: theme.surfaceAlt; border.width: 1; border.color: theme.borderSubtle
                ColumnLayout {
                    id: genRowsCol; anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                    spacing: 7
                    Repeater {
                        model: (cardDetailDialog.viewData.rows && cardDetailDialog.viewData.rows.length)
                            ? cardDetailDialog.viewData.rows
                            : (cardDetailDialog.dataCard.details || []).slice(0, 4)
                        delegate: RowLayout {
                            required property var modelData
                            Layout.fillWidth: true; spacing: 10
                            Text { Layout.fillWidth: true; text: modelData.label || ""; color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                            Text { Layout.maximumWidth: 360; horizontalAlignment: Text.AlignRight; text: modelData.value || "—"; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                        }
                    }
                }
            }

            // ==== COLLAPSIBLE TECHNICAL DETAILS (Thresholds, raw telemetry, sensor limits) ====
            ActionButton {
                objectName: "guardianTechnicalToggle"
                quiet: true
                text: cardDetailDialog.expanded ? "Teknik ayrıntıları gizle  ▴" : "Teknik ayrıntıları göster  ▾"
                onClicked: cardDetailDialog.expanded = !cardDetailDialog.expanded
            }
            Rectangle {
                Layout.fillWidth: true
                visible: cardDetailDialog.expanded
                implicitHeight: techCol.implicitHeight + 20
                radius: 10; color: theme.surface; border.width: 1; border.color: theme.borderSubtle
                ColumnLayout {
                    id: techCol
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                    spacing: 6
                    Text {
                        Layout.fillWidth: true
                        visible: Boolean(cardDetailDialog.dataCard.summary_tr)
                        text: cardDetailDialog.dataCard.summary_tr || ""
                        color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.Wrap; textFormat: Text.PlainText
                    }
                    Repeater {
                        model: cardDetailDialog.dataCard.details || []
                        delegate: RowLayout {
                            required property var modelData
                            Layout.fillWidth: true; spacing: 10
                            Text { Layout.preferredWidth: 195; text: modelData.label || ""; color: theme.muted; font.pixelSize: 12; wrapMode: Text.Wrap; textFormat: Text.PlainText }
                            Text { Layout.fillWidth: true; text: modelData.value || ""; color: theme.text; font.pixelSize: 12; wrapMode: Text.Wrap; textFormat: Text.PlainText }
                        }
                    }
                }
            }
            Rectangle {
                Layout.fillWidth: true
                visible: root.selectedCard && root.selectedCard.id === "suspicious_apps" && Boolean((backend.automation.guardianSecurityInvestigation || ({})).summary)
                radius: 8; color: theme.codeBg; border.color: theme.borderSubtle; border.width: 1
                implicitHeight: invDlgTxt.implicitHeight + 16
                TextEdit {
                    id: invDlgTxt
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                    readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
                    color: theme.textSecondary; font.pixelSize: 12
                    text: String((backend.automation.guardianSecurityInvestigation || ({})).summary || "")
                }
            }
        }
    }

    RowLayout {
        Layout.fillWidth: true
        spacing: 8
        ActionButton {
            objectName: "guardianCardDetailAction"
            compact: true; primary: true
            visible: Boolean(root.selectedCard && root.selectedCard.action_label)
            enabled: !backend.automation.busy
            text: root.selectedCard ? (root.selectedCard.action_label || "") : ""
            onClicked: if (root.selectedCard) root.runCardAction(root.selectedCard.action_key)
        }
        ActionButton {
            objectName: "guardianCardInvestigateBtn"
            compact: true
            visible: Boolean(cardDetailDialog.viewData.investigate_card_id)
            enabled: !backend.automation.busy
            text: "Yaver ile incele"
            onClicked: {
                var cid = String(cardDetailDialog.viewData.investigate_card_id || "")
                cardDetailDialog.close()
                if (cid) backend.automation.investigateGuardianCardWithYaver(cid)
            }
        }
        ActionButton {
            objectName: "guardianCardOpenSettingsBtn"
            compact: true; quiet: true
            visible: cardDetailDialog.viewKind === "realtime" || cardDetailDialog.viewKind === "privacy"
            text: "Koruma Ayarları"
            onClicked: {
                cardDetailDialog.close()
                root.tab = 3
            }
        }
        Item { Layout.fillWidth: true }
        ActionButton {
            objectName: "guardianCardDetailClose"
            compact: true; quiet: true
            text: "Kapat"
            onClicked: cardDetailDialog.close()
        }
    }
}

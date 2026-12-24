import QtQuick
import QtQuick.Layouts

// Part of HealthSecurityPage; "root" and "theme" are that page's.
UiScrollView {
    id: histScroll
    ColumnLayout {
        width: histScroll.availableWidth - 4
        spacing: 10
        RowLayout {
            Layout.fillWidth: true
            spacing: 8
            Flow {
                Layout.fillWidth: true
                spacing: 8
                TabAction { chip: true; text: "Tümü"; selected: root.historyFilter === "all"; onClicked: root.historyFilter = "all" }
                TabAction { chip: true; text: "Çözülenler (" + root.scoped(root.resolvedIssues).length + ")"; selected: root.historyFilter === "resolved"; onClicked: root.historyFilter = "resolved" }
                TabAction { chip: true; text: "Doğrulananlar (" + root.scoped(root.ackIssues).length + ")"; selected: root.historyFilter === "acknowledged"; onClicked: root.historyFilter = "acknowledged" }
                TabAction { chip: true; objectName: "hsHistoryNotifications"; text: "Olay kaydı (" + root.scopedLogHistory().length + ")"; selected: root.historyFilter === "log"; onClicked: root.historyFilter = "log" }
                TabAction {
                    objectName: "hsHistoryUpdates"
                    visible: root.scope === "security"
                    text: "Güncelleme geçmişi (" + ((root.feedState.history || []).length) + ")"
                    selected: root.historyFilter === "updates"
                    onClicked: root.historyFilter = "updates"
                }
                TabAction { chip: true; text: (root.scope === "security" ? "Güvenlik Kapsamı (" : "Sağlık Kapsamı (") + root.domainMeasured + "/" + root.domainCoverage.length + ")"; selected: root.historyFilter === "coverage"; onClicked: root.historyFilter = "coverage" }
            }
            ActionButton {
                objectName: "clearMuhafızHistoryBtn"
                compact: true; quiet: true; tone: "danger"
                visible: (root.scoped(root.resolvedIssues).length + root.scoped(root.ackIssues).length + root.scopedLogHistory().length) > 0
                text: "Geçmişi temizle"
                onClicked: clearGuardianHistoryDialog.open()
            }
        }
        EmptyState {
            Layout.fillWidth: true
            visible: root.historyFilter !== "log" && root.historyFilter !== "coverage" && root.historyFilter !== "updates" && root.historyItems().length === 0
            glyph: "clock"
            text: "Bu filtrede kayıt yok."
        }
        EmptyState {
            Layout.fillWidth: true
            visible: root.historyFilter === "updates" && ((root.feedState.history || []).length === 0)
            glyph: "refresh"
            text: "Henüz güvenlik güncelleme kaydı yok."
        }
        Repeater {
            model: (root.historyFilter === "log" || root.historyFilter === "coverage" || root.historyFilter === "updates") ? [] : root.historyItems()
            delegate: IssueCard { required property var modelData; issue: modelData }
        }
        Repeater {
            model: root.historyFilter === "updates" ? (root.feedState.history || []) : []
            delegate: SurfaceCard {
                required property var modelData
                Layout.fillWidth: true
                implicitHeight: updHistCol.implicitHeight + 16
                ColumnLayout {
                    id: updHistCol
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 8 }
                    spacing: 2
                    Text {
                        Layout.fillWidth: true
                        text: (modelData.at_tr || "") + " · " + ({
                            ok: "Başarılı",
                            partial: "Kısmen güncel",
                            rolled_back: "Geri alındı",
                            offline_cached: "Çevrimdışı",
                            error: "Başarısız"
                        }[modelData.status] || String(modelData.status || "Güncelleme"))
                        color: modelData.status === "ok" ? theme.success : (modelData.status === "partial" ? theme.warning : (modelData.status === "error" || modelData.status === "rolled_back" ? theme.danger : theme.text))
                        font.pixelSize: 12; font.weight: Font.Medium; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                    Text {
                        Layout.fillWidth: true
                        text: String(modelData.detail || "")
                        color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                }
            }
        }
        Repeater {
            model: root.historyFilter === "log" ? root.scopedLogHistory() : []
            delegate: SurfaceCard {
                id: logCard
                required property var modelData
                property bool techOpen: false
                Layout.fillWidth: true
                implicitHeight: logCol.implicitHeight + 20
                ColumnLayout {
                    id: logCol
                    anchors { left: parent.left; right: parent.right; top: parent.top; margins: 10 }
                    spacing: 6
                    RowLayout {
                        Layout.fillWidth: true
                        spacing: 8
                        Text {
                            Layout.fillWidth: true
                            text: (modelData.created_tr || "") + " · " + (modelData.title_tr || "Olay kaydı")
                            color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                        }
                        ActionButton {
                            compact: true; quiet: true
                            text: logCard.techOpen ? "Teknik ayrıntıları gizle" : "Teknik ayrıntıları göster"
                            onClicked: logCard.techOpen = !logCard.techOpen
                        }
                        ActionButton {
                            objectName: "deleteHistoryLog_" + (modelData.id || "")
                            compact: true; quiet: true; tone: "danger"
                            text: "Sil"
                            onClicked: backend.automation.deleteGuardianHistoryLog(modelData.id)
                        }
                    }
                    Text {
                        Layout.fillWidth: true
                        text: String(modelData.plain_what || modelData.what_happened_tr || modelData.measurements_tr || "")
                        color: theme.textSecondary; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                    }
                    Rectangle {
                        Layout.fillWidth: true
                        visible: logCard.techOpen
                        radius: 8; color: theme.codeBg; border.color: theme.borderSubtle; border.width: 1
                        implicitHeight: logTechTxt.implicitHeight + 14
                        TextEdit {
                            id: logTechTxt
                            anchors { left: parent.left; right: parent.right; top: parent.top; margins: 7 }
                            readOnly: true; selectByMouse: true; wrapMode: TextEdit.Wrap
                            color: theme.textSecondary; font.pixelSize: 12; font.family: "monospace"
                            text: root.formatTechLines(modelData.technical_details, String(modelData.measurements_tr || ("Kural: " + (modelData.rule_id || "—"))))
                        }
                    }
                }
            }
        }
        SurfaceCard {
            Layout.fillWidth: true
            visible: root.historyFilter === "coverage" && root.domainCoverage.length > 0
            implicitHeight: covList.implicitHeight + 20
            ColumnLayout {
                id: covList
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                spacing: 8
                Repeater {
                    model: root.domainCoverage
                    delegate: RowLayout {
                        required property var modelData
                        Layout.fillWidth: true
                        spacing: 10
                        Rectangle { width: 8; height: 8; radius: 4; color: modelData.available ? theme.success : theme.info; Layout.alignment: Qt.AlignTop; Layout.topMargin: 4 }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 1
                            RowLayout {
                                Layout.fillWidth: true
                                Text { Layout.fillWidth: true; text: modelData.area || ""; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold }
                                Text { text: modelData.status || ""; color: modelData.available ? theme.success : theme.info; font.pixelSize: 12 }
                            }
                            Text { Layout.fillWidth: true; text: modelData.detail || ""; color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap }
                        }
                    }
                }
            }
        }
        SurfaceCard {
            objectName: "extendedCoverageCard"
            Layout.fillWidth: true
            visible: root.scope === "security" && root.historyFilter === "coverage" && ((root.extendedCoverage.categories || []).length > 0)
            implicitHeight: extCovCol.implicitHeight + 24
            ColumnLayout {
                id: extCovCol
                anchors { left: parent.left; right: parent.right; top: parent.top; margins: 12 }
                spacing: 10
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 8
                    Text {
                        Layout.fillWidth: true
                        text: "Genişletilmiş Güvenlik Kapsamı (Ek Yüzeyler)"
                        color: theme.text; font.pixelSize: 13; font.weight: Font.DemiBold
                        textFormat: Text.PlainText
                    }
                    Text {
                        visible: Boolean(root.extendedCoverage.checked_at_tr)
                        text: "Son denetim: " + String(root.extendedCoverage.checked_at_tr || "")
                        color: theme.muted; font.pixelSize: 12; textFormat: Text.PlainText
                    }
                }
                Flow {
                    Layout.fillWidth: true
                    spacing: 6
                    Repeater {
                        model: [
                            { key: "audited", label: "Denetlendi", cnt: Number((root.extendedCoverage.badge_counts || {}).audited || 0) },
                            { key: "affected", label: "Açık kayıt", cnt: Number((root.extendedCoverage.badge_counts || {}).affected || 0) },
                            { key: "outdated_unknown", label: "Yeni sürüm", cnt: Number((root.extendedCoverage.badge_counts || {}).outdated_unknown || 0) },
                            { key: "unverified", label: "Doğrulanamadı", cnt: Number((root.extendedCoverage.badge_counts || {}).unverified || 0) }
                        ]
                        delegate: Rectangle {
                            required property var modelData
                            readonly property color bTone: root.extStatusColor(modelData.key)
                            radius: 8; implicitHeight: 22; implicitWidth: bLbl.implicitWidth + 14
                            color: Qt.rgba(bTone.r, bTone.g, bTone.b, 0.14)
                            border.width: 1; border.color: Qt.rgba(bTone.r, bTone.g, bTone.b, 0.4)
                            Text {
                                id: bLbl; anchors.centerIn: parent
                                text: modelData.label + ": " + modelData.cnt
                                color: bTone; font.pixelSize: 12; font.weight: Font.Medium; textFormat: Text.PlainText
                            }
                        }
                    }
                }
                Repeater {
                    model: root.extendedCoverage.categories || []
                    delegate: RowLayout {
                        required property var modelData
                        readonly property color rowTone: root.extStatusColor(modelData.status)
                        Layout.fillWidth: true
                        spacing: 10
                        Rectangle { width: 8; height: 8; radius: 4; color: rowTone; Layout.alignment: Qt.AlignTop; Layout.topMargin: 5 }
                        ColumnLayout {
                            Layout.fillWidth: true
                            spacing: 2
                            RowLayout {
                                Layout.fillWidth: true
                                spacing: 8
                                Text { Layout.fillWidth: true; text: modelData.title_tr || ""; color: theme.text; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                Rectangle {
                                    radius: 8; implicitHeight: 20; implicitWidth: stTxt.implicitWidth + 12
                                    color: Qt.rgba(rowTone.r, rowTone.g, rowTone.b, 0.14)
                                    border.width: 1; border.color: Qt.rgba(rowTone.r, rowTone.g, rowTone.b, 0.35)
                                    Text { id: stTxt; anchors.centerIn: parent; text: modelData.badge_tr || ""; color: rowTone; font.pixelSize: 12; font.weight: Font.DemiBold; textFormat: Text.PlainText }
                                }
                            }
                            Text {
                                visible: modelData.id === "python_deps" && Number(modelData.total_count || 0) > 0
                                Layout.fillWidth: true
                                text: Number(modelData.total_count || 0) + " Python paketinden "
                                    + Number(modelData.affected_count || 0) + "'i etkilendi ("
                                    + Number(modelData.clean_count || 0) + " tanesinde bilinen açık kaydı yok)."
                                color: Number(modelData.affected_count || 0) > 0 ? theme.warning : theme.success
                                font.pixelSize: 12; font.weight: Font.Medium; wrapMode: Text.WordWrap; textFormat: Text.PlainText
                            }
                            Text { Layout.fillWidth: true; text: modelData.note_tr || ""; color: theme.muted; font.pixelSize: 12; wrapMode: Text.WordWrap; textFormat: Text.PlainText }
                        }
                    }
                }
            }
        }
        Item { Layout.preferredHeight: 6 }
    }
}
